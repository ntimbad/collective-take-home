# Sync and data model: design

## Intent
Copy Ledgerly's transactions into Postgres, so the app can filter and summarize quickly and keeps working when Ledgerly is down. Every other feature reads this copy, so it has to stay correct as rows are added, changed and deleted upstream.

## Goals, non-goals, anti-goals
**Goals**
- Ledgerly stays the source of truth. Our table is a cache that can be rebuilt at any time.
- Every edit, pending-to-posted change and deletion at Ledgerly reaches our copy.
- When Ledgerly is down, the member still sees their data, clearly marked as stale.
- The member can ask for the latest data at any time (Refresh).
- A page load never waits for Ledgerly.
- One failed request to Ledgerly doesn't waste a whole crawl.

**Non-goals**
- Auth and multiple members. The contract has no concept of a member.
- Incremental sync. The contract offers nothing to sync from (see Constraints).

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
| No webhooks and no `updated_since` filter. The list is sorted by `posted_on`, not by when a row changed. | contract | A full crawl is the only way to see every change and deletion. |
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
| How does a page pick up changes from a sync that finishes later? | Reload the table by itself, or offer a link | **Offer a link** | Reloading would move rows and drop a category the member picked but hasn't saved. |

## Design
**Data model:** `Transaction` holds the contract's fields plus `synced_at` (set by Postgres on every local write). Indexes on `(posted_on, id)` and `(category, posted_on, id)`, which also cover lookups by `posted_on` or `category` alone. `SyncState` is a single row with `last_synced_at`, `last_attempt_ok`, `skipped` (malformed rows in the last good sync) and `data_version`, a counter that goes up when a sync changes any row. `SyncJob` has one row per sync, described below.

**Our category list:** `meals, software, travel, office, taxes, other, income`, served by `GET /api/categories`. The contract doesn't define categories. `NULL` means uncategorized, and `other` is a real choice.

**Sync (`sync.py`):**
1. Crawl every page over one keep-alive connection until `next_cursor` is `null`. A page that times out, can't connect, or returns 429 or 5xx is retried up to 3 times, after a random wait of up to 0.5s, 1s, then 2s. If it still fails, stop and change nothing.
2. Dedupe by `id`, and check every row against the contract. Skip malformed ones: a missing or wrong-typed field, an impossible date, a negative amount, an unknown `direction` or `status`, or text Postgres can't store. If over half are malformed, stop and change nothing, because the format has changed.
3. Confirm each local row the crawl didn't return. A malformed row was returned, so it isn't missing: our last good copy stays.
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
| `reason` | `startup`, `read`, `refresh` or `retry` |
| `run_at` | Don't start before this time |
| `lease_expires_at` | A running job is presumed dead after this |
| `created_at`, `started_at`, `finished_at` | Timing |
| `pages`, `seen`, `upserted`, `deleted`, `skipped`, `error` | What happened. For skipped rows, `error` lists up to 5 IDs with the bad field, never its value. |

- **No pile-ups:** a partial unique index allows one `queued` job, so 100 page loads add one job.
- **One sync at a time:** a second partial unique index allows one `running` job. This replaces the advisory lock.
- **Claiming:** the worker takes the queued job that is due with `SELECT ... FOR UPDATE SKIP LOCKED`, so several workers are safe.
- **Lease:** 60s, renewed after every page and every confirmation. If it expires, any worker marks the job `failed` and queues a retry that is due now.
- **A worker that lost its lease can't write.** Marking the job `succeeded` happens in the same transaction as the rows, and only works if the job is still `running`. Otherwise everything rolls back.
- **After a failure**, the worker queues a retry. The wait is 30s, doubling with each failure in a row, up to 10 minutes. Failed Refresh clicks don't count, so clicking during an outage doesn't push the retry further away.
- **History:** finished jobs are kept for 7 days.

**What adds a job:**
- **A read** of transactions, summary or review adds one if the last success is over 60s old and no job is queued or running. It then answers from our copy right away.
- **Refresh** always wants a crawl that starts after the click. If one is running, it queues the next. If a retry is waiting, it's moved up to now.
- **Startup** runs one sync before the web server starts, so the first page has data. If Ledgerly is down, the server starts anyway.

**The worker** (`manage.py sync_worker`, the `worker` service) looks for a due job every second. It waits for migrations before starting, and Docker restarts it if it dies.

**API:**

| Endpoint | Returns |
|---|---|
| `POST /api/sync` | `202` with the job: `{id, state, error, ...}` |
| `GET /api/sync/jobs/{id}` | The job, or `404` |
| `GET /api/sync/status` | `{last_synced_at, stale, syncing, data_version, skipped}`. The three reads include these fields too. |

**`stale`** is true if the last attempt failed, or if a job has been due for over 60s and no live worker is running it. A job that waited behind a long run counts from when that run ended. The age of the copy alone doesn't make it stale: after a quiet night the copy is old, but nothing is wrong. **`syncing`** is true while a job is running or due.

**Refresh button** (`web/src/refresh.tsx`, in the top bar on every page):
- It shows "Synced 10:42 AM", from the latest API response with `last_synced_at`.
- Clicking it disables it, shows "Refreshing…" and checks the job every second. On success, the current page refetches and the "To categorize" badge recounts.
- If the job fails, it says "Couldn't get the latest from Ledgerly. Showing saved data." and leaves the page as it is. After 60s without a result, it says "This is taking longer than usual. Showing saved data."
- The refetch remounts the page, so a category picked but not yet saved with Update is dropped. The member pressed Refresh, so we show Ledgerly's latest.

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
| Refresh is clicked during a crawl | A second job runs after it, because the crawl may already have passed the row that changed. |
| No worker is running | Pages still load. After 60s they are marked stale. |
| Ledgerly sends a malformed row | It's skipped, counted and shown in the banner. If we have an older good copy, it stays. The row syncs normally once it's fixed. |
| A category save gets a malformed reply | `502`, and our row doesn't change. The next sync picks up what Ledgerly saved. |
| A crawl hits an unexpected error, such as a page with no `data` | The job fails with the error recorded. Pages still load, marked stale. |
| Ledgerly sends `""` for a category we store as `NULL` | Normalized before comparing, so it isn't counted as a change. |
| The member recategorizes during a crawl | The row was written after the crawl started, so sync skips it this time. The next sync refreshes it. |

## Known limits
- **Vendor load:** every sync still costs about N/100 requests, even when nothing changed. The worker makes pages fast and syncs reliable, but only webhooks or a change feed from the vendor cuts the crawling. See `NOTES.md` trade-off #1.
- **The first load after a quiet spell shows older data** until the sync finishes and the link appears.
- **Clocks:** job times (`run_at`, leases) use each machine's own clock. A difference of a few seconds only shifts when a job starts or expires. If workers' clocks were more than a minute apart, they could take over each other's live jobs. No old data would be saved, but syncs could keep failing.
- **One queue for everyone.** With several members, both unique indexes would include `member_id`.
- **Mass deletes:** each missing row costs one `GET`. Cap it per sync if thousands of rows are deleted upstream.

## Done when
- `docker compose up --build` on a clean volume gives 5 rows with no manual step.
- Syncing twice still gives 5 rows. The second sync returns `upserted == 0` and `deleted == 0`.
- After `curl -X POST localhost:8080/v1/transactions` with `posted_on: "2026-13-45"`, a sync has `state: succeeded` and `skipped: 1`, and the page shows the banner.
- `curl -X DELETE localhost:8080/v1/transactions/txn_000005`, then `POST /api/sync`, returns `202` and removes the row locally once the job has `state: succeeded` and `deleted: 1`.
- With the vendor stopped, reads return cached rows with `stale: true`. With no cache, they return `503`.
- With the worker stopped and the copy over 60s old, `GET /api/transactions` still answers right away, and says `stale: true` 60s later. Starting the worker clears it.
- With 10,000 transactions, `GET /api/transactions` during a crawl takes under 200 ms.
- In the UI, after deleting a row at Ledgerly, clicking Refresh removes it without a page reload, and the "Synced" time updates. With the vendor stopped, Refresh shows "Couldn't get the latest from Ledgerly" and the rows stay.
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

Run: `docker compose exec api python manage.py test transactions`
