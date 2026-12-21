# Sync and data model: design

## Intent
Copy Ledgerly's transactions into Postgres, so the app can filter and summarize quickly and keeps working when Ledgerly is down. Every other feature reads this copy, so it has to stay correct as rows are added, changed and deleted upstream.

## Goals, non-goals, anti-goals
**Goals**
- Ledgerly stays the source of truth. Our table is a cache that can be rebuilt at any time.
- Every new row, edit, pending-to-posted change and deletion at Ledgerly reaches our copy. Recent ones arrive with the next sync. Older ones arrive by the next morning.
- A sync costs a page or two of vendor requests, not a crawl of the member's whole history.
- When Ledgerly is down, the member still sees their data, clearly marked as stale.
- The member can ask for the last 2 days at any time (the "Sync last 2 days" button).
- A page load never waits for Ledgerly.
- One failed request to Ledgerly doesn't waste a whole crawl.

**Non-goals**
- Auth and multiple members. The contract has no concept of a member.
- True incremental sync. The contract offers no change feed (see Constraints). The recent crawl is a cost cut that rests on an assumption (see Approaches).

**Anti-goals**
- Deleting a transaction that still exists at Ledgerly.
- Showing "no transactions" when the truth is "we couldn't reach Ledgerly".
- A sync quietly undoing a category the member just saved.
- Sync stopping without anyone noticing, for example because the worker died.
- The table moving while the member is working in it.

## Depends on
Nothing. Every other spec depends on this one.

## Constraints
| Constraint | Source | What we do |
|---|---|---|
| Ledgerly has no filtering or aggregation, only `limit` (max 100) and `cursor` | contract | Keep a copy and filter and sum in SQL. Crawl with `limit=100`. |
| No webhooks and no `updated_since` filter. The list is sorted by `posted_on`, not by when a row changed. | contract | Only a full crawl sees every change and deletion, so one runs every night. |
| `POST /v1/transactions` stores whatever `posted_on` the client sends, including past dates | vendor code | Nothing in Ledgerly makes new rows land at the top of the list. The recent crawl assumes it instead (see Approaches). |
| `id` is unique and stable | contract | Primary key. Upsert by `id`. |
| Money is integer cents, always positive, with `direction` giving the sign | contract | `BigIntegerField`. Never float. |
| `posted_on` is the member's local date | contract | `DateField`, no timezone conversion. |
| Rows change: pending posts under the same `id`, `PUT` edits `category`/`description`, `updated_at` changes | contract | Upsert overwrites the row. |
| Rows can be deleted | contract | Delete locally, but only after confirming (see Design). |
| The cursor is a plain offset into a list sorted by `posted_on` descending | vendor code | Rows added or removed mid-crawl shift the list, so a row can repeat or be skipped. Dedupe by `id`. Confirm before deleting. |
| Ledgerly accepts any category string, including `""` | vendor code | Normalize `null`, `""` and whitespace to `NULL`. |

## Approaches
| Question | Options | Picked | Why |
|---|---|---|---|
| Where do reads come from? | Proxy every request to Ledgerly, or keep a copy in Postgres | **Copy** | Ledgerly can't filter or sum, so a proxy would fetch every page on every request, and the app would go down with the vendor. The cost is staleness, which we show. |
| How do we find deletions? | Delete whatever a complete crawl didn't return, or confirm each missing row with `GET /v1/transactions/{id}` | **Confirm** | The offset cursor can skip a row that still exists, and the crawl still finishes cleanly. A confirmation `GET` costs nothing when nothing is missing, which is normal. |
| How do we avoid undoing a recategorize saved mid-crawl? | Keep whichever copy has the newer `updated_at`, or skip rows written locally after the crawl started | **Skip** | Comparing timestamps never heals if the vendor's clock goes backwards. Skipping targets exactly the race, and the next sync refreshes the row. |
| Where does sync run? | Inside the request, in a thread in the web server, in Celery with Redis, or in a worker process with a job table in Postgres | **Worker and Postgres job table** | Inside a request, a page waits for the whole crawl. A thread dies with the web server, and each web process would run its own. Celery adds two dependencies for one kind of job. Postgres is already here, and jobs in it survive restarts. |
| How much does each sync crawl? | Every page every time; the last 2 days plus a full crawl nightly; or the last 2 days plus everything back to our oldest pending row | **The last 2 days, and a full crawl nightly** | **Assumption, not in the contract:** a new row's `posted_on` is the day Ledgerly received it. Then new rows always land at the top, and a member with 10,000 transactions costs 1–2 pages per sync instead of 101. Two days, not one, because `posted_on` is the member's local date and our cutoff uses the UTC date. Reaching back to pending rows would keep crawling deep for any row slow to post. The cost: older edits, deletions and postings wait for the nightly crawl. |
| How does a page pick up changes from a sync that finishes later? | Reload the table by itself, or offer a link | **Offer a link** | Reloading would move rows and drop a category the member picked but hasn't saved. |

## Design
**Data model:** `Transaction` holds the contract's fields plus `synced_at` (set by Postgres on every local write). Indexes on `(posted_on, id)` and `(category, posted_on, id)`, which also cover lookups by `posted_on` or `category` alone. `SyncState` is a single row with `last_synced_at` (any good sync), `last_full_synced_at` (the last good full crawl), `last_attempt_ok`, `skipped` (malformed rows in the last good sync) and `data_version`, a counter that goes up when a sync changes any row. `SyncJob` has one row per sync, described below.

**Our category list:** `meals, software, travel, office, taxes, other, income`, served by `GET /api/categories`. The contract doesn't define categories. `NULL` means uncategorized, and `other` is a real choice.

**Sync (`sync.py`):**
1. Crawl from the top over one keep-alive connection. A full crawl goes until `next_cursor` is `null`. A recent crawl stops after the first page whose last row is dated before today minus 2 days. If that row's date can't be read, it keeps going. A page that times out, can't connect, or returns 429 or 5xx is retried up to 3 times, after a random wait of up to 0.5s, 1s, then 2s. If it still fails, stop and change nothing.
2. Dedupe by `id`, and check every row against the contract. Skip malformed ones: a missing or wrong-typed field, an impossible date, a negative amount, an unknown `direction` or `status`, or text Postgres can't store. If over half are malformed, stop and change nothing, because the format has changed.
3. Confirm each local row the crawl didn't return, within the dates it covered: all of them for a full crawl, only those dated on or after the cutoff for a recent one. A malformed row was returned, so it isn't missing: our last good copy stays.
   Results of the `GET`:
   - `404`: really deleted, so delete it.
   - `200`: the crawl skipped it, so keep it and upsert the returned row.
   - Any other error: unsure, so keep it.
4. Compare each crawled row with our copy, field by field, and keep only new or changed rows. A sync with nothing new writes and locks nothing. Comparing content rather than `updated_at` applies a difference in either direction.
5. In one DB transaction, lock the changed rows, skip any written locally since the crawl started (both times come from Postgres's clock, because the web server and the worker have their own), upsert the rest, delete the confirmed ones, and mark the job as succeeded.

Steps 1 to 3 call the vendor before the transaction opens. Step 5 touches only the database.

**Jobs (`jobs.py`, table `SyncJob`):**

| Column | Meaning |
|---|---|
| `state` | `queued`, `running`, `succeeded` or `failed`. A job runs once. A retry is a new job. |
| `reason` | `startup`, `read`, `refresh`, `retry` or `nightly` |
| `mode` | `recent` (the last 2 days) or `full` |
| `run_at` | Don't start before this time |
| `lease_expires_at` | A running job is presumed dead after this |
| `created_at`, `started_at`, `finished_at` | Timing |
| `pages`, `seen`, `upserted`, `deleted`, `skipped`, `error` | What happened. For skipped rows, `error` lists up to 5 IDs with the bad field, never its value. |

- **No pile-ups:** a partial unique index allows one `queued` job, so 100 page loads add one job.
- **One sync at a time:** a second partial unique index allows one `running` job. This replaces the advisory lock.
- **Claiming:** the worker takes the queued job that is due with `SELECT ... FOR UPDATE SKIP LOCKED`, so several workers are safe.
- **Lease:** 60s, renewed after every page and every confirmation. If it expires, any worker marks the job `failed` and queues a retry that is due now.
- **A worker that lost its lease can't write.** Marking the job `succeeded` happens in the same transaction as the rows, and only works if the job is still `running`. Otherwise everything rolls back.
- **After a failure**, the worker queues a retry. The wait is 30s, doubling with each failure in a row, up to 10 minutes. Failed button clicks don't count, so clicking during an outage doesn't push the retry further away.
- **History:** finished jobs are kept for 7 days.
- **Which mode:** a job is `full` if it's the nightly one, if it's a retry of a full one, if `?mode=full` asked for it, or if no full crawl has succeeded in 26 hours (the first sync, or a missed night). Otherwise it's `recent`. Asking for a full crawl turns a queued recent job into a full one, never the other way round.

**What adds a job:**
- **A read** of transactions, summary or review adds one if the last success is over 60s old and no job is queued or running. It then answers from our copy right away.
- **The "Sync last 2 days" button** (`reason: refresh`) always wants a crawl that starts after the click. If one is running, it queues the next. If a retry is waiting, it's moved up to now.
- **Nightly:** the worker queues a full crawl once after 08:00 UTC (`NIGHTLY_SYNC_HOUR_UTC`), unless one was asked for since then. That's midnight Pacific.
- **Startup** runs one sync before the web server starts, so the first page has data. If Ledgerly is down, the server starts anyway.

**The worker** (`manage.py sync_worker`, the `worker` service) looks for a due job every second. It waits for migrations before starting, and Docker restarts it if it dies.

**API:**

| Endpoint | Returns |
|---|---|
| `POST /api/sync` | `202` with the job: `{id, state, reason, mode, error, ...}`. `?mode=full` asks for a full crawl. Any other `mode` returns `400`. |
| `GET /api/sync/jobs/{id}` | The job, or `404` |
| `GET /api/sync/status` | `{last_synced_at, last_full_synced_at, stale, syncing, data_version, skipped}`. The three reads include these fields too. |

**`stale`** is true if the last attempt failed, or if a job has been due for over 60s and no live worker is running it. A job that waited behind a long run counts from when that run ended. The age of the copy alone doesn't make it stale: after a quiet night the copy is old, but nothing is wrong. **`syncing`** is true while a job is running or due.

**"Sync last 2 days" button** (`web/src/refresh.tsx`, in the top bar on every page). It was called "Refresh" until syncs stopped crawling everything: a member would expect Refresh to pick up any change, and an edit to an older row waits for the nightly crawl. Hovering it says so: "Older changes sync overnight."
- Beside it, two lines from the latest API response: "Last 2 days synced 1:31 PM" (`last_synced_at`) and "Full sync 1:30 PM" (`last_full_synced_at`, or "not yet"). Showing both makes it plain that an edit to an older row waits for the full sync. A full sync also counts as a 2-day one, so the first time is never older than the second.
- Clicking it disables it, shows "Syncing…" and checks the job every second. On success, the current page refetches and the "To categorize" badge recounts.
- If the job fails, it says "Couldn't get the latest from Ledgerly. Showing saved data." and leaves the page as it is. After 60s without a result, it says "This is taking longer than usual. Showing saved data."
- The refetch remounts the page, so a category picked but not yet saved with Update is dropped. The member asked for a sync, so we show Ledgerly's latest.

**New data link:** if a page loads while `syncing` or `stale` is true, the app keeps checking the status until neither is: every 2s during a sync, every 15s between retries. If `data_version` went up, it shows "New data available. Show". Clicking it refetches the page. The rows never change without a click.

**Stale banner:** it follows the latest status, not the one the page loaded with. It appears if the sync that page asked for fails, and goes away when a retry works. If rows were skipped, it says "1 transaction from Ledgerly couldn't be read, so this list may be incomplete. We'll keep trying." Totals that quietly leave out money would mislead.

**When Ledgerly is down:** reads serve the cache with `stale: true` and `last_synced_at`. If we have never synced, `GET /api/transactions` returns `503 vendor_unavailable`, so the UI can say "couldn't load" instead of "no transactions". The banner says "We can't get the latest from Ledgerly right now", which is also true when the worker is down. Only `vendor.py` talks to Ledgerly, with a 5s timeout and a typed `VendorError`.

## Edge cases
| Case | Handling |
|---|---|
| A page fails mid-crawl | Raise before touching the DB. Nothing changes, and the cache is marked stale. |
| The same row appears twice in a crawl | Dedupe by `id`. |
| The crawl skips a row that still exists | The confirmation `GET` returns 200, so we keep the row. |
| Confirmation times out | Keep the row. The next sync checks it again. |
| Many requests find the copy old at once | The unique index lets one add a job. The rest carry on. |
| The worker is killed mid-crawl | Nothing was written. The lease expires within 60s, and the next worker retries. |
| A worker stalls past its lease, then wakes up | Its job is no longer `running`, so its write rolls back. |
| The button is clicked during a crawl | A second job runs after it, because the crawl may already have passed the row that changed. |
| No worker is running | Pages still load. After 60s they are marked stale. |
| Ledgerly sends a malformed row | It's skipped, counted and shown in the banner. If we have an older good copy, it stays. The row syncs normally once it's fixed. |
| A category save gets a malformed reply | `502`, and our row doesn't change. The next sync picks up what Ledgerly saved. |
| A crawl hits an unexpected error, such as a page with no `data` | The job fails with the error recorded. Pages still load, marked stale. |
| A row older than 2 days is edited or deleted at Ledgerly | A recent crawl doesn't reach it, so it isn't treated as missing. The nightly crawl picks it up. |
| A new row arrives with an old date, such as a new member's history | It breaks the assumption. It appears after the nightly crawl, or right away with `?mode=full`. The seed script asks for a full crawl. |
| The last row on a page is malformed | Its date can't be read, so a recent crawl keeps going instead of stopping early. |
| The nightly crawl fails | Its retry is a full crawl too. |
| The worker is down at the nightly hour | The first sync after 26 hours without a full crawl is a full one. |
| Ledgerly sends `""` for a category we store as `NULL` | Normalized before comparing, so it isn't counted as a change. |
| The member recategorizes during a crawl | The row was written after the crawl started, so sync skips it this time. The next sync refreshes it. |

## Known limits
- **Vendor load:** a sync costs 1–2 requests for a typical member, plus about N/100 once a night. Only webhooks or a change feed from the vendor removes the nightly crawl. See `NOTES.md` trade-off #1.
- **The recent crawl rests on an assumption.** If Ledgerly ever backdates new rows, they appear only after the nightly crawl. A pending row older than 2 days that posts, and an edit or deletion of an older row, also wait up to a day, unless someone asks for a full crawl.
- **One field, two meanings.** The monthly summary uses `posted_on` as the day the money moved, and the recent crawl uses it as the day Ledgerly received the row. They only agree if banks send rows the day they happen. A separate `created_at` from Ledgerly would remove the assumption.
- **One nightly hour for everyone.** With many members, the nightly crawls would be spread out over the night.
- **A wasted crawl on startup.** If a full crawl is due, page loads during the startup crawl queue a second full one.
- **The first load after a quiet spell shows older data** until the sync finishes and the link appears.
- **Clocks:** job times (`run_at`, leases) use each machine's own clock. A difference of a few seconds only shifts when a job starts or expires. If workers' clocks were more than a minute apart, they could take over each other's live jobs. No old data would be saved, but syncs could keep failing.
- **One queue for everyone.** With several members, both unique indexes would include `member_id`.
- **Mass deletes:** each missing row costs one `GET`. Cap it per sync if thousands of rows are deleted upstream.

## Done when
- `docker compose up --build` on a clean volume gives 5 rows with no manual step.
- Syncing twice still gives 5 rows. The second sync returns `upserted == 0` and `deleted == 0`.
- After `curl -X POST localhost:8080/v1/transactions` with `posted_on: "2026-13-45"`, a sync has `state: succeeded` and `skipped: 1`, and the page shows the banner.
- After `curl -X DELETE localhost:8080/v1/transactions/txn_000005` (dated Oct 14), `POST /api/sync` gives `mode: recent` and `deleted: 0`, and the row stays. `POST /api/sync?mode=full` returns `202` and removes it once the job has `state: succeeded` and `deleted: 1`.
- After `python3 scripts/generate_transactions.py --count 3000 --api ''` on the seed data (3,005 rows over 90 days), `just sync` gives `mode: recent` and `pages: 2`, and `just sync --full` gives `mode: full` and `pages: 31`.
- With the vendor stopped, reads return cached rows with `stale: true`. With no cache, they return `503`.
- With the worker stopped and the copy over 60s old, `GET /api/transactions` still answers right away, and says `stale: true` 60s later. Starting the worker clears it.
- With 10,000 transactions, `GET /api/transactions` during a crawl takes under 200 ms.
- In the UI, after adding a row at Ledgerly dated today, clicking "Sync last 2 days" shows it without a page reload, and the "Last 2 days synced" time updates while "Full sync" stays the same. With the vendor stopped, the button shows "Couldn't get the latest from Ledgerly" and the rows stay.
- These tests pass:
  - idempotent upsert, field update, normalization, dedupe
  - confirmed delete (404), skipped row kept (200), unsure row kept (error), no confirmation calls when nothing is missing
  - failed crawl changes nothing, stale cache served
  - a category saved mid-crawl survives, even when the web server's clock is 5 minutes slow or fast
  - unchanged sync writes nothing, only the changed row is written, a change with the same `updated_at` is applied
  - 100 reads add one job, a second worker can't claim a running job, an expired lease is retried, a worker that lost its lease writes nothing
  - a malformed row is skipped and the rest saved, a bad version of a known row keeps our copy, and mostly malformed rows fail the sync
  - a page is retried on a timeout, 429 or 5xx but not on other 4xx, and the wait after failed jobs doubles up to 10 minutes
  - an old copy alone isn't stale, but an unclaimed due job is
  - a crawl of 3 pages uses 1 TCP connection (against a local HTTP/1.1 server)
  - a recent crawl stops at the cutoff, leaves older rows alone and still deletes a recent one, and a full crawl finds old deletions
  - status reports when each kind of sync last finished, and a recent sync doesn't move the full one
  - the first sync is full, later ones are recent, an overdue full crawl runs at the next sync, the nightly one is queued once after the hour, and a failed full crawl retries as full

Run: `docker compose exec api python manage.py test transactions`
