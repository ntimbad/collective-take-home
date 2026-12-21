# Notes

## What I built, and the decisions I made

A Django and Postgres API with a React app, all started by `docker compose up --build`. Each feature has a design spec in `docs/superpowers/specs/`. In reading order: `sync`, `transactions-page`, `monthly-summary`, `recategorize`, `to-categorize`.

| # | Feature | What the member gets |
|---|---|---|
| 0 | **Sync** | A copy of Ledgerly's data in Postgres, so filters and totals are fast and the app still works when Ledgerly is down (stale banner, "last synced"). A background worker keeps it up to date, so pages never wait for Ledgerly. |
| 1 | **Transactions** | Filter by category (including Uncategorized), date range and status. Filters live in the URL. Paging uses a stable keyset cursor. |
| 2 | **Monthly summary** | Spend, income, net and spend by category. Each bar links to the matching transactions. It opens on the latest month with data. |
| 3 | **Recategorize** | An inline dropdown with explicit Update and Cancel. Saved to Ledgerly first, then the local row is updated from Ledgerly's reply. |
| 4 | **To categorize** | Every uncategorized row, 50 at a time, each with a suggested category and the reason. See below. |

**Data and sync**
- **Ledgerly is the source of truth.** Our table is a cache that can be rebuilt. Writes go to Ledgerly first, and we only store what it confirms.
- **A full crawl on every sync**, because Ledgerly has no webhooks or change feed. It doesn't scale (trade-off #1).
- **A worker runs the syncs, not page loads.** Jobs live in a Postgres table, so there's no new infrastructure. With 10,000 transactions, a page load that finds an old copy went from 401 ms to 13 ms (trade-off #1).
- **Deletes are confirmed one at a time** with `GET /v1/transactions/{id}`, because the offset cursor can skip rows (trade-off #2).
- **Sync can't undo a recategorize.** It skips rows we wrote locally after the crawl started. Both times come from Postgres, because the web server and the worker each have their own clock.
- **A malformed row from Ledgerly is skipped, not fatal.** The rest still sync, our last good copy stays, and the member is told (trade-off #13).
- **Integer cents and the member's local date** everywhere, with no float and no timezone conversion.

**Money rules**
- **Only `income` credits are income.** A refund reduces its category's spend. A credit with no category goes to review (trade-off #3).
- **A debit can't be marked `income`.** The API, the dropdown and the suggester all block it.
- **Pending rows are counted and flagged**, because leaving them out understates spend (trade-off #4).
- **`other` is a choice and `null` means nobody has looked.** We own the category list and validate writes, because Ledgerly accepts any string (trade-off #6).

**Experience**
- **Nothing changes on screen until Ledgerly confirms.** A failed save keeps the member's choice and says so, and Update retries.
- **A recategorized row stays put** until the next load, even if it no longer matches the filter, so it doesn't vanish mid-click.
- **Every page has loading, empty, error and stale states**, and debits and credits differ by sign as well as color.

## Day two: making it hold up as data grows

The first version worked, but it was built for 5 rows and one member. On day two I followed the hint to treat it as a real system, and rebuilt the parts that break as data grows. I measured each change with real numbers, and I built the next most important ones instead of only writing them down.

| Change | Why | Evidence |
|---|---|---|
| **Sync moved to a background worker** (trade-off #1) | A page load used to wait for a full crawl of Ledgerly | Page load with 10,000 transactions: 401 ms → 13 ms |
| **The job queue is a Postgres table** | No new infrastructure. Two unique indexes allow one waiting and one running job. | 8 workers raced for the same job 20 times: exactly one won each time |
| **Leases, and saving the rows with the job result** | A dead worker is replaced. A stalled one can't save old data when it wakes. | Killed the worker mid-crawl: the retry succeeded, no rows lost |
| **Retries** | A page is retried 3 times. A failed sync is retried after 30 s, doubling to 10 minutes. | Stopped Ledgerly, then started it: the app recovered without a click |
| **One clock for "who saved last"** (AI-wrong #8) | The worker and the web server have separate clocks | A test with the web server's clock 5 minutes off failed before the fix |
| **Malformed rows skipped** (trade-off #13) | One bad row used to stop every sync | A transaction dated `2026-13-45`: the sync succeeded and the page said so |
| **The list cursor uses the index** (trade-off #11) | A deep page read from the newest row down | 1M rows: 133 ms → 0.085 ms |
| **An index for the category filter** | Filtering by category read and sorted every match | 1M rows, `travel`: 22.9 ms → 0.2 ms. Uncategorized didn't improve (AI-wrong #10) |
| **"To categorize" is paged** | It returned every row, and loaded the whole history to suggest categories | 50 rows a page. History is counted in Postgres, so it's one row per merchant and category |

What didn't change: every sync still makes about N/100 vendor requests. The worker makes pages fast and syncs reliable, but only a change feed from Ledgerly makes the crawl cheap.

## My idea (#4): a "To categorize" list with category suggestions

**The problem:** self-employed members have to categorize their own spending, and it usually waits until tax time. Every uncategorized row makes the monthly summary less true and tax prep harder.

**What I built:** a "To categorize" page listing every transaction with no category, 50 at a time. The nav shows how many are waiting. Each one shows a suggested category and the reason for it, with Accept or a dropdown to pick something else. The summary shows a badge ("1 uncategorized, $312.75 not in a category") that links to it.

Suggestions come from three tiers, and the first one with an answer wins:
1. **The member's own history** for that merchant ("You categorized Figma as software 2 times").
2. **A small table of well-known merchants** (Delta is travel).
3. **An LLM**, off by default. It only sees merchant, description and amount, and its answer must be one of our categories.

**Decisions:**
- Suggestions are never applied automatically. Wrong money data is worse than missing data.
- A credit with no category is on the list, because it might be income or a refund.
- `other` is not on the list, because it's a deliberate choice.
- History beats rules, because the member's own habits matter more than our guess.

**How I'd know it worked:**
- The share of spend, by dollars, that's categorized.
- The median time from a transaction arriving to it being categorized.
- The acceptance rate for each tier. A low rate for one tier means its suggestions are wrong.
- Fewer uncategorized rows per member per week.

## Where AI helped, and where it was wrong

AI wrote most of the first plans and code quickly. The places where I had to step in are the parts I'd most want to talk about.

### 1. The AI picked the sync design without asking whether it scales
**What the AI did:** the plan mirrored Ledgerly into Postgres with a full crawl on every sync and a lazy refresh every 60s. It listed incremental sync only as an "out of scope" next step. The scale question appeared as a single line in an interview-prep file, not as a design risk. When I asked what "cache" meant here, the AI explained the design without mentioning what it costs.

**What I did:** I asked what happens with millions of members. Each sync re-downloads a member's whole history, around 100 requests for 10k transactions. One sync a minute for 1M active members is about 1.7M vendor requests per second. Ledgerly also has no webhooks and no `updated_since` filter, so the fix has to come partly from the vendor.

**Result:** scale is now trade-off #1 below. The full crawl stays because it fits this exercise, and the path forward is written down: webhooks or an incremental feed from the vendor, background workers, per-member scheduling, and, for established accounts only, a recent-pages hybrid crawl until the vendor offers more (see #7).

### 2. "A complete crawl makes it safe to delete" was wrong
**What the AI did:** the sync deleted any local row that a complete crawl didn't return. It treated "the crawl finished without errors" as proof that a missing row had been deleted at Ledgerly.

**Why that's wrong:** Ledgerly's cursor is a plain offset (`vendor/server.py`). If a row is deleted mid-crawl, later rows shift up by one, and the row at the page boundary gets skipped. The crawl still finishes cleanly, so we'd delete a real transaction from the member's list and summary.

**What I did:** the AI first suggested waiting for a row to miss two syncs in a row, and called the problem a nice-to-have because the row comes back on the next sync. I pushed for confirming each missing row with `GET /v1/transactions/{id}` before deleting:
- `404` means delete it.
- `200` means the crawl skipped it, so keep it and refresh it.
- Any other error means we're unsure, so keep it.

That's correct immediately, and it usually costs nothing extra, because normally nothing is missing. "A transaction briefly disappears" isn't acceptable in a money app.

### 3. Questioning whether rows really change found the offset cursor
**What the AI did:** the plan assumed the cursor was an offset and that rows change, without checking either.

**What I did:** I asked whether rows really change and what the contract says. The contract does promise it: pending rows post under the same `id`, and `updated_at` changes. Reading `vendor/server.py` then confirmed the offset cursor, which is what exposed #2. It also showed the mock never actually switches a row from pending to posted. We plan for that anyway because the contract promises it.

### 4. Mocked tests were hiding the most important assumption
**What the AI did:** every sync test mocked `vendor.get` and assumed a real HTTP 404 becomes `not_found`. If that mapping were wrong, sync would never delete anything, and every test would still pass.

**What I did:** I asked whether the missing-row path and the `GET` were really covered. That led to tests for the HTTP-to-error mapping in `vendor.py` (404 is `not_found`; 500, unreachable and timeout are not), plus mixed-result and failure cases for the confirmation step.

### 5. Cutting issues that only exist because Ledgerly is a mock
**What the AI did:** it listed "Ledgerly keeps state in memory, so a restart wipes recategorizations" as the second-biggest discussion point, and put it in the plans.

**What I did:** I cut it. Ledgerly stands in for a real vendor, so its in-memory store isn't a product problem. Raising it would spend interview time on the test harness instead of the product. That's now a rule for writing specs in `CLAUDE.md`.

### 6. A sync could quietly undo a recategorize
**What the AI did:** it built recategorize (vendor first, then the local row from the vendor's response) and said the change "shows up everywhere". It didn't check how that interacts with sync.

**What I did:** I asked how a pending row becomes posted when we've already called `PUT` on it. Working through that showed a race. Sync downloads the whole list, then writes at the end. If the member recategorizes in between, sync writes its older copy over the new category. Ledgerly still had the right value, so the next sync would fix it, but for up to a minute the member would see their change undone.

**Result:** sync now locks the rows it's about to write and skips any we wrote locally after the crawl started. A `PUT` that arrives during that write waits for the lock, then saves on top. I also raised an open question for the vendor (trade-off #9).

**And the AI's first fix was wrong too.** It first compared `updated_at` ("keep ours if it's newer"). While testing the "To categorize" page, a row was stuck on a category Ledgerly no longer had. The mock had restarted with older seed timestamps, so sync kept the stale local copy forever. A real vendor's clock shouldn't go backwards, but a fix that never heals if it does is the wrong fix. The current rule targets exactly the race, and a test now recategorizes in the middle of a crawl instead of faking it with timestamps.

### 7. The hybrid crawl assumed rows arrive in date order
**What the AI did:** to cut vendor load, it proposed crawling only the recent pages often, "since new and pending rows land there", plus a full crawl nightly. It then suggested a 14-day window for "recent".

**What I did:** I pointed out that `posted_on` can be in the past for a row that arrives today, for example when a new member connects an account and their history comes in reverse order. Ledgerly sorts by `posted_on`, not by arrival, so those rows land deep in the list where a recent-pages crawl never looks. The contract doesn't even say which date `posted_on` is (purchase or settlement), and there's no `created_at`.

**Result:** the hybrid crawl is now described as a cost trade-off for established accounts, not a correctness fix. New members and new accounts get full crawls, and only a vendor change feed or webhooks closes the gap (trade-off #1).

### 8. Moving sync to a worker quietly added a second clock
**What the AI did:** sync skips rows the member saved after the crawl started. It compares the time the crawl started with the time each row was saved. Once sync moved to a worker, those two times came from two different processes. The AI noted this as a "known limit" and moved on.

**What I did:** I asked whether that check still protects a category saved during a sync. Walking through it showed that if the web server's clock ran behind the worker's, a fresh change would look older than the crawl and be overwritten. I asked for both sides to use one clock.

**Result:** both times now come from Postgres (`clock_timestamp()`, not `NOW()`, which is when the transaction started). A test with the web server's clock 5 minutes slow or fast failed on the old code and passes now.

### 9. The first "stale" rule would have cried wolf every morning
**What the AI did:** its design said to show the stale banner if nothing had synced for 5 minutes.

**What happened:** the AI caught this itself while writing the plan. After a quiet night, every first visit would have said "Ledgerly isn't responding" when nothing was wrong. The banner now means something failed: the last sync failed, or a job has waited over 60 s with no worker picking it up.

### 10. Not every index helps, so measure
**What the AI did:** it proposed a `(category, posted_on, id)` index for the category filter, including Uncategorized.

**What the measurement showed:** on 1M rows, `travel` went from 22.9 ms to 0.2 ms. Uncategorized didn't improve (1.6 ms to 1.8 ms), because Postgres can't use a `category IS NULL` condition to read the index in date order. That's fine while the "To categorize" list is short, which is its goal. A small index covering only uncategorized rows would fix it if it ever grows.

### 11. A second AI review caught what the first pass missed
An independent AI reviewer read the finished background sync. It found that if Ledgerly was down when a page loaded, the banner didn't appear until the next page, because the page only checked for new data, not for failure. The fix makes the banner follow the latest status. It also found that clicking Refresh during an outage pushed the automatic retry further away, up to 10 minutes. The lesson is the same as #4: the first pass passing its own tests isn't proof.

## What I'd do with another day

In priority order:

1. **Multiple members and auth.** Per-member vendor credentials, sync scoped to each member, and strict data isolation (trade-off #7). This is the biggest gap for a real product.
2. **Cut the crawling.** The worker is built (day two), but every sync is still a full crawl. Add per-member scheduling and a shared rate limit against Ledgerly. For established accounts, crawl the first pages often and run a full crawl nightly; new members and new accounts get full crawls, because their history arrives in any date order. Ask Ledgerly for webhooks and a change feed (trade-off #1).
3. **Keep the member's category when a row posts.** If a row goes from pending to posted and loses a category we set, write it back. If the bank posts under a new `id`, match on merchant, amount and date to carry the category over (trade-off #9).
4. **Measure and store the suggestions.** Compute suggestions when a row arrives, and store them, instead of while the page loads (trade-off #12). Log Accept and override for each tier, so we can track the metrics above. Add bulk accept ("Accept all 12 Figma suggestions") and undo.
5. **UI tests.** The backend is well tested, but the frontend has none. Add a few end-to-end tests: filter, recategorize, see the summary change, clear "To categorize".
6. **Build on clean categories.** Business vs. personal tagging, a quarterly estimated-tax set-aside, and a CSV export for an accountant.

---

## Trade-offs worth discussing

### 1. Sync does not scale (the big one)

**What I built:** Postgres holds a copy of Ledgerly's data. Every sync does a full crawl: it fetches every page, upserts by `id`, and deletes rows Ledgerly no longer returns. A worker process runs the syncs: on startup, when the member clicks Refresh, and when a read finds the copy older than 60s. The read doesn't wait.

**Why it fits this exercise:** there are 5 rows and one member. The contract has no webhooks and no `updated_since` filter, and it sorts by `posted_on`, not `updated_at`. That means a full crawl is the only way to be sure we've caught every edit and deletion.

**Why it breaks at scale:**
- Each sync re-downloads a member's whole history. 10k transactions means about 100 requests, even when nothing changed.
- 1M active members syncing once a minute is about 17k syncs/s, or roughly 1.7M vendor requests/s. The vendor would rate-limit us long before that.
- Most syncs find no changes, so almost all of that work is wasted.

**What I'd do in a real product:**
1. Ask Ledgerly for **webhooks** and an **incremental change feed** (`updated_since` or a change cursor). This is the real fix.
2. **Schedule per member:** sync on webhook, on activity, or nightly, not on a fixed 60s timer.
3. Add a **shared rate limit** against the vendor, across all workers.
4. Until the vendor adds those, a **hybrid crawl** for established accounts: crawl the first pages often and run a full crawl nightly. It cuts vendor load, but it isn't correct on its own. The list is sorted by `posted_on`, not by when a row arrived, so anything that arrives dated in the past lands deep in the list and waits for the nightly crawl:
   - **Onboarding or a newly connected account**, where months of history arrive at once or in any order.
   - **Late or corrected bank rows** with an old `posted_on`.
   - **Edits and deletes on old rows.**

   So new members and new accounts get full crawls until several in a row find nothing new in old dates, Refresh always does a full crawl, and a nightly crawl that finds many old rows puts that member back on full crawls. Between full crawls, nothing in the contract tells us an old row arrived, so only a change feed or webhooks from the vendor closes the gap.

**Already built: a background worker with a job table in Postgres.** At first, the crawl ran inside the page load. Measured with 10,000 transactions, when the copy is over 60s old:

| | Crawl in the page load | Worker |
|---|---|---|
| Page load (median) | 401 ms | 13 ms |
| One failed vendor request | Wastes the crawl | That page is retried up to 3 times |
| Vendor requests per sync | 101 | 101 |

Ledgerly runs on the same machine here, so its replies are almost instant. If each request took 100 ms, the old page load would have taken about 10 seconds.

- **One waiting job and one running job at most,** enforced by two partial unique indexes. 100 page loads add one job.
- **If a worker dies,** its 60s lease expires and another worker retries. I killed one mid-crawl: the retry succeeded and no rows were lost.
- **A stalled worker can't save old data.** The rows and "job succeeded" are saved in one transaction, which only commits if the worker still holds the job.
- **A malformed row doesn't block the rest.** It's skipped, the member is told, and our last good copy of it stays. If over half the rows are malformed, the sync fails instead, because Ledgerly's format has probably changed.
- **Why not Celery and Redis:** two more services to run for one kind of job. I'd switch if we had many kinds of jobs, or more than Postgres can comfortably hand out.
- **The cost:** the first page after a quiet spell shows older data for a moment, then offers "New data available. Show".

A sync also writes and locks only rows that changed, and the crawl reuses one connection. None of this reduces vendor requests, which only the steps above can do.

**What stays the same at scale:** reads come from our database, writes go to the vendor first, the vendor is the source of truth, and the app falls back to stale data when the vendor is down.

### 2. The cursor is an offset, and rows change
The contract says rows change: "A pending row can later post with the same `id` and changes", and `updated_at` "changes whenever the row changes." Rows can also be edited with `PUT`, deleted, or added. Upserting by `id` handles edits and pending-to-posted.

The harder part is the cursor. It's a plain offset into a list sorted by `posted_on` descending. If a row is deleted or inserted during a crawl, every later row shifts:
- **A delete during the crawl** means one row gets **skipped**. If we then delete everything we didn't see, we remove a row that still exists.
- **An insert during the crawl** means one row appears **twice**.

**What I do:**
- Dedupe by `id` within a crawl.
- Before deleting a row the crawl didn't return, confirm it with `GET /v1/transactions/{id}`. A `404` means delete it. A `200` means the crawl skipped it, so we keep it and refresh it. Any other error means we're unsure, so we keep it.
- Make all vendor calls before the DB transaction, then upsert and delete in a single transaction.

**Limits:** each missing row costs one GET, so a mass delete upstream would need a cap per sync. The real fix is a stable keyset cursor, like `(posted_on, id)`, or a change feed from the vendor.

### 3. Income versus refunds
A `credit` is not automatically income. A refund at a merchant is a credit in a spend category, and counting it as income overstates earnings. The summary nets refunds against their spend category and counts only `income` credits as income. A credit with a `null` category is ambiguous, so it goes to review instead of being assumed to be income. For a self-employed member, getting income wrong affects taxes.

The reverse case came up while testing. Marking a debit (a Delta flight) as `income` saved fine, but the summary didn't change: debits are never income, so it stayed spend in a bar labelled "income". I chose to **block income on debits** in the API, the dropdown and the suggester rather than support negative income. Real negative income exists (refunding a client, a bounced payment), but it's rare, and blocking prevents a confusing mistake. A row that's already a debit marked income at the vendor still shows as spend under "income". A real product would send it to review.

### 4. Pending transactions
Pending rows can post later with a different amount or merchant under the same `id`. Do we include them in the monthly summary? I include them and flag them. Leaving them out understates spend, and including them silently can show numbers that later change.

### 5. Concurrent edits
The vendor `PUT` has no version check, so two tabs editing the same row means the last write wins. We could compare `updated_at` before writing, but the vendor can't enforce that, so a race is still possible. We refetch after every write so the UI shows what Ledgerly actually stored.

### 6. Who owns the category list
Ledgerly accepts any string as a category. We define our own fixed list and validate writes against it. Open question: what should we show when the vendor sends a category outside our list? Today we normalize empty or whitespace to uncategorized. A real product needs a mapping layer. Also, `other` is a deliberate choice by the member, while `null` means nobody has looked at it yet.

### 7. Multiple members and auth
The contract has no concept of a member, just one shared list. A real product needs per-member vendor credentials, sync scoped to each member, and strict data isolation in our database. That is out of scope here, and it is the first thing I'd build next.

### 8. Freshness and the user experience
The data is usually about 60s old at most. It's older on the first load after a quiet spell, until the sync finishes, or if the vendor is down. The UI shows "last synced" and a stale banner. Is that acceptable for a money app? For spending insights, probably yes. For anything involving balances or payments, it is not.

### 9. Does posting keep the member's category?
Status belongs to the bank and category belongs to the member. Our `PUT` sends only `{"category": ...}`, so it never touches status. When the bank settles a pending charge, Ledgerly flips the same row to `posted`, and the next sync copies that, along with any amount or merchant change.

The contract says a pending row "can later post with the same `id`", but not whether the category survives posting. If a real vendor reset it, the member's choice would quietly disappear. Two things I'd do:
- **Ask the vendor** whether posting keeps the category.
- **Guard against it anyway:** if a row goes from pending to posted and loses a category we set, write the category back, or at least send the row to review.

A related case: a bank could drop the pending row and post a new one under a different `id`. Sync handles that correctly (the old row's `GET` returns 404, so it's deleted, and the new row is inserted), but the category is lost. Matching on merchant, amount and date could carry it over.

The mock never moves a row from pending to posted, so none of this shows up in the demo.

### 10. Which date is `posted_on`?
The contract only says "`YYYY-MM-DD`, the member's local date". It doesn't say whether that's the purchase date or the date the bank settled it, or what it holds while a row is pending. It isn't when Ledgerly received the row: the creator supplies it, so a row created today can be dated in March. There's no `created_at`.

Two things depend on it:
- **The monthly summary groups by `posted_on`.** A purchase on Oct 31 that settles Nov 2 could count in either month, and a pending row's date may move when it posts.
- **Sync can't use it to find new rows** (see #1 and AI-wrong #7).

I'd ask the vendor which date it is, what it holds for pending rows, and whether they can add `created_at`.

### 11. Our list cursor didn't let Postgres skip ahead (fixed)
`GET /api/transactions` pages with a keyset cursor on `(posted_on, id)`, so results are correct when rows are added or deleted. But the condition was first written as `posted_on < p OR (posted_on = p AND id < x)`, and Postgres can't start the index scan at the cursor from an `OR`. It walked from the newest row and threw rows away, which is what an offset does.

On a 1M-row copy, one deep page took 133 ms and discarded 793,000 rows. Adding `posted_on <= p` lets the scan start at the cursor's day: 0.085 ms, discarding 200 rows. The first page is fast either way, so it never shows with demo data. A test now checks the query plan, because the results are the same with or without the fix.

### 12. LLM suggestions run inside the request, one row at a time
With `SUGGEST_LLM_ENABLED=true`, `GET /api/review` asks the LLM for each row that the cheaper tiers couldn't suggest for, one after another, each with a 10s timeout. A page of 50 could take minutes to load. It's off by default, so the demo never hits it.

The fix is to compute suggestions in a background job when a row arrives, store them per transaction, and have the page read the stored ones.

### 13. A malformed row: skip it, or fail the sync?
Before day two, one bad row from Ledgerly (a missing field, an impossible date) stopped every sync until Ledgerly fixed it. Now it's skipped and the rest sync. Three rules make that safe:
- **We never delete because of a bad row.** It was in the crawl, so it isn't missing, and our last good copy stays. Otherwise skipping would look like a deletion.
- **Skipping isn't silent.** The page says "1 transaction from Ledgerly couldn't be read, so these numbers may be incomplete". Totals that quietly leave out money would mislead.
- **If over half the rows are bad, the sync fails** and saves nothing. That isn't a stray row: Ledgerly probably changed its format, and the member should see "out of date", not a half-empty month. "Half" is a judgment call.

The job records which rows were skipped and which field was wrong, but never the value, because it ends up in logs.

### 14. The job queue lives in Postgres
**Why not Celery and Redis:** two more services to run, for one kind of job. Postgres already gives us what we need: unique indexes to stop duplicates, `SKIP LOCKED` so workers don't collide, and transactions so a job's result and its rows commit together.

**When I'd switch:** many kinds of jobs, or more jobs than Postgres can comfortably hand out. With many members, each member would get their own queue: `member_id` would go into both unique indexes.

**Its own limits:** the worker checks for jobs once a second instead of being notified. Job times like leases still use each worker's own clock, so workers more than a minute apart could take over each other's live jobs. No old data would be saved, but syncs could keep failing.
