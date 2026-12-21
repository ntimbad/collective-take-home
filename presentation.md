# Ledger: what I built and why

A money app for self-employed members, on top of Ledgerly, a third-party bank-data vendor.

- **Four features:** transactions, monthly summary, recategorize, and my idea, "To categorize".
- **Underneath them all:** a sync that keeps a correct copy of Ledgerly's data.
- **Built to hold up as data grows:** each scaling claim below comes with a measurement.

---

## The setup

```
 Browser (React)  ──►  Our API (Django)  ──►  Postgres (our copy)
                                                ▲
                          Worker  ──── sync ────┘
                            │
                            └── crawl ──►  Ledgerly (source of truth)
```

What Ledgerly gives us, and what that forces:

| Ledgerly | Consequence |
|---|---|
| Only `limit` and `cursor`. No filtering, no totals. | We keep a copy and filter and sum in SQL. |
| No webhooks, no "changed since" filter | Only a full crawl sees every change and delete, so one runs nightly. |
| The cursor is a plain offset (read in `vendor/server.py`) | Rows shift mid-crawl, so a row can be skipped or repeated. |
| Accepts any category string, including `""` | We own the category list and validate it ourselves. |

---

## Sync: the foundation

**Decision: keep a copy in Postgres instead of proxying every request.**
- *Why:* Ledgerly can't filter or sum, so a proxy would fetch every page on every request, and the app would go down with the vendor.
- *Cost:* staleness, which we show ("Last 2 days synced 1:31 PM", "Full sync 1:30 PM", stale banner).

**Why a full crawl at all?** We can't tell which rows changed without looking at them all:
- **Any row can change, on any page:** a pending row posts, a category is edited, the bank corrects an old row. Ledgerly has no "changed since" filter.
- **Any row can be deleted**, and a deletion leaves no trace. We only notice it by seeing what's missing.

**Why only 2 days the rest of the time? An assumption, made on purpose.** I assume a new row's `posted_on` is the day Ledgerly received it, so new rows land at the top of the list. The contract doesn't say this, and the mock accepts any date. If it's wrong, a backdated row (a new member's history, a late bank row) waits for the nightly crawl, or for `just sync --full`.

**What is `posted_on`?** The contract only says "the member's local date". It doesn't say whether that's the purchase date or the settlement date, or what it holds while pending. It doesn't say it's when Ledgerly received the row either. That's the assumption above, and there's no `created_at` to check it against. A question for the vendor.

How one sync works:
1. Crawl from the top over one connection: back to 2 days ago, or every page for the nightly crawl. Retry a failed page up to 3 times. If it still fails, change nothing.
2. Dedupe by `id`, since the offset cursor can repeat rows. Skip malformed rows.
3. **Confirm each missing row** in the dates crawled with `GET /v1/transactions/{id}`: 404 deletes, 200 keeps, any error keeps.
4. Write only rows that changed, compared field by field.
5. Skip rows the member changed while the crawl ran.

When it runs: on startup, on "Sync last 2 days", when a read finds the copy over 60s old, and a full crawl nightly. **A page load never waits for it:** it adds a job to a Postgres table, and a worker picks it up.

---

## Sync: the callouts

| Callout | Why it matters |
|---|---|
| **A clean crawl is not proof a row was deleted** | The offset cursor can skip a row that still exists. Deleting on absence would remove a real transaction. One `GET` per missing row fixes it, and normally nothing is missing. |
| **Sync can't undo a recategorize** | A crawl takes a snapshot, then writes. A category saved in between would be overwritten. We skip rows written after the crawl started, by Postgres's clock, because the worker and web server have their own. A test with the web server's clock 5 minutes off lost the category before this fix. |
| **We compare content, not `updated_at`** | "Newer wins" never heals if the vendor's clock goes backwards. A real bug we hit. |
| **A sync reads 2 pages, not 31** | Measured with 3,055 transactions. The nightly crawl, a missed night and a failed full crawl all fall back to a full one. |
| **Page loads don't wait for Ledgerly** | With 10,000 transactions and an old copy: 401 ms before, 13 ms with the worker. |
| **Two unique indexes run the queue** | At most one job waiting and one running. 100 page loads add one job, and two workers can't crawl at once. |
| **A dead or stalled worker is safe** | Its lease expires and another worker retries. If the first one wakes up, it can't save: the rows and "job succeeded" commit together or not at all. Killed one mid-crawl: the retry succeeded, nothing lost. |
| **Retries with growing waits** | A failed page is retried 3 times. A failed sync is retried after 30s, doubling to 10 minutes. Stopped Ledgerly, then started it: recovered with no click. |
| **One bad row doesn't stop the sync** | It's skipped, the member is told, and our last good copy stays. It must never look "missing", or we'd delete it. Tried with a row dated `2026-13-45`. |
| **Vendor down: data stays, clearly marked** | Reads serve the copy with a stale banner. Never synced: "Couldn't load", not "No transactions". |

**The honest limit:** the recent crawl rests on an assumption about `posted_on`, and every member still needs a full crawl each night. The real fix is a change feed, webhooks, or at least a `created_at` from the vendor.

---

## 1. Transactions page

Filter by category (including Uncategorized), date range and status. Page through any number of rows.

| Decision | Why |
|---|---|
| Filter in SQL, not the browser | The browser would need every row up front. |
| **Keyset cursor** on `(posted_on, id)`, not an offset | An offset skips or repeats rows when the list changes, the same flaw as Ledgerly's cursor. |
| Filters live in the URL | Reload keeps them, back and forward work, links can be shared. |
| Unknown category or bad date returns **400** | A typo shouldn't look like "no results". |
| Each row carries `signed_amount_cents` | The client never guesses the sign. Debits and credits differ by sign **and** color. |

**Callouts, measured on 1M rows:**
- **The cursor was correct but not index-friendly.** Its `OR` condition made Postgres walk from the newest row: 133 ms for a deep page. Adding `posted_on <= p` brought it to 0.085 ms, and a test checks the query plan.
- **An index on `(category, posted_on, id)`** took the `travel` filter from 22.9 ms to 0.2 ms. Uncategorized didn't improve: Postgres can't read `IS NULL` in date order from it. Fine while that list stays short.

---

## 2. Monthly summary

Spend, income, net and spend by category for a chosen month.

| Decision | Why |
|---|---|
| **A refund reduces its category's spend**, it isn't income | Counting it as income overstates earnings, and members pay tax on income. |
| **A credit with no category goes to review**, not income | It could be income or a refund. We don't guess with money. |
| Pending rows are included **and flagged** | Leaving them out understates spend. The flag says which number may change. |
| `income` is blocked on debits | Money going out is almost never income. Prevents a confusing summary. |
| Negative category totals are shown as-is | The totals have to add up. |
| Opens on the latest month with data | The seed is October; today is December. |

**October check:** 4599 + 2400 + 31275 − 2400 = **$358.74 spend**, **$8,500.00 income**.

**Callout:** the contract doesn't say whether `posted_on` is the purchase or the settlement date, so an Oct 31 purchase could land in November. A question for the vendor.

---

## 3. Recategorize

Pick a category on any row, then Update. Saved to Ledgerly, shown everywhere.

| Decision | Why |
|---|---|
| **Write to Ledgerly first**, then save its reply locally | Ledgerly is the source of truth. We never show a category it didn't store. |
| The row changes **only after Ledgerly confirms** | The member always knows whether it saved. Failures say so and can be retried. |
| **Explicit Update**, not save-on-select | A slip on the dropdown doesn't change money data. Cancel backs out. |
| Validate against our list before calling the vendor | Ledgerly accepts any string. |
| A vendor 404 deletes our copy too | The transaction is gone upstream. |

"Shows up everywhere" is free: the list, summary and badge all read the same table.

**Callouts:**
- Two tabs editing one row: the last write wins. The vendor's `PUT` has no version check.
- Does a category survive pending → posted? The contract doesn't say. Ask the vendor, and guard against it anyway.

---

## 4. My idea: "To categorize"

**The problem:** self-employed members categorize their own spending, and it waits until tax time. Every uncategorized row makes the summary less true and tax prep harder.

**What I built:** one list of everything with no category, 50 at a time, a count in the nav, and a suggestion with its reason on every row. Accept in one click, or pick something else.

Suggestions, first tier with an answer wins:
1. **Your own history** for that merchant: "You categorized Figma as software 2 times".
2. **A table of well-known merchants:** Delta is travel.
3. **An LLM, off by default.** It sees merchant, description and amount only, and its answer must be one of our categories.

---

## 4. "To categorize": decisions and how I'd measure it

| Decision | Why |
|---|---|
| **Never auto-apply** a suggestion | A wrong category quietly skews the summary and taxes. |
| History beats rules, and the LLM is last | Your habits matter more than our guess. The LLM costs money, raises privacy questions, and can make things up. |
| A credit with no category is on the list | It might be income or a refund. |
| `other` is not on the list | It's a deliberate choice, unlike "nobody looked". |
| **Paged, 50 at a time**, with the same cursor as Transactions | The count and total still cover every row. Clearing a page loads the next. |
| History is counted in Postgres | One row per merchant and category, not one per transaction, so suggestions stay cheap per page. |

**How I'd know it worked:**
- The share of spend, in dollars, that's categorized.
- The median time from a transaction arriving to it being categorized.
- The acceptance rate per tier. A low rate means that tier is wrong.

**Callout:** with the LLM on, suggestions run one row at a time inside the request. They belong in a background job.

---

## Where AI was wrong (and I caught it)

AI wrote most of the first plans and code quickly. The interesting part is where I had to step in.

| # | What the AI did | What I did |
|---|---|---|
| 1 | Picked a full-crawl sync without asking if it scales | Asked about millions of members. Scale is now trade-off #1. |
| 2 | Deleted any row a clean crawl didn't return | Pushed for confirming each one with a `GET` |
| 4 | Mocked tests hid whether a real 404 means "not found" | Added tests against real HTTP |
| 6 | Sync could undo a recategorize, and its first fix ("newer wins") never healed | Targeted the race exactly |
| 7 | Hybrid crawl assumed new rows land in recent pages | Onboarding brings old-dated rows. I later made the assumption on purpose, written down, with a nightly full crawl behind it. |
| 8 | Moving sync to a worker added a second clock, and the AI filed it as a "known limit" | Asked if a category saved mid-sync was still safe. Now one clock (Postgres), with a test. |
| 10 | Proposed an index for the category filter, including Uncategorized | Measured: 100× faster for `travel`, no change for Uncategorized |
| 11 | Background sync passed its own tests | A second AI review found the banner missing during an outage. Fixed with tests. |

Full detail in `NOTES.md`.

---

## What I'd do with another day

1. **Multiple members and auth.** Per-member credentials and strict data isolation. The biggest gap for a real product. The job queue would get one queue per member.
2. **Cut the nightly crawl.** Spread it over the night, add per-member scheduling and a shared rate limit. Ask the vendor for a change feed, or a `created_at` to replace the assumption.
3. **Keep the member's category when a row posts.**
4. **Store suggestions** when a row arrives, not while the page loads. Measure them per tier. Add bulk accept and undo.
5. **UI tests.** The backend has 151; the frontend has none.
6. **Build on clean categories:** business vs. personal, a quarterly tax set-aside, CSV export for an accountant.

---

## Demo script (about 10 minutes)

Before starting: `just reset && just up` for a clean stack with the 5 seed rows.

1. **Transactions:** filter to Software, then to Oct 14–21. Reload; the filters stay.
2. **Summary:** October opens. $358.74 spend, $8,500.00 income. Point at the $312.75 pending note and the uncategorized badge.
3. **To categorize:** Delta shows "travel, Known merchant". Click **Accept**.
4. **Back to Summary:** travel is $312.75, uncategorized is gone. The nav badge dropped.
5. **Recategorize** any row to something else, and show "Updating…" then "Updated".
6. **Failure states** (do this last, because restarting the vendor resets it to the seed data): `docker compose stop vendor`.
   - Click "Sync last 2 days": "Couldn't get the latest from Ledgerly. Showing saved data."
   - Try an Update: "Update failed", and the category doesn't change.
   - `docker compose start vendor` afterwards.
7. **Optional, for paging:** `just seed 120`, then `just pages`. The October totals change after seeding, so show step 2 first.
8. **Optional, the worker:** `docker compose logs -f worker` in a second terminal, then click "Sync last 2 days" and watch the job run.
   - A malformed row: `curl -X POST localhost:8080/v1/transactions -d '{"account_id":"a","posted_on":"2026-13-45","amount_cents":1200,"direction":"debit","merchant":"Uber"}'`, then click "Sync last 2 days". The sync succeeds and the banner says 1 transaction couldn't be read. Delete it with `curl -X DELETE localhost:8080/v1/transactions/<id>` and sync again.
   - No worker: `docker compose stop worker`, then click "Sync last 2 days". Pages still load instantly, and the banner appears after 60s. `docker compose start worker` clears it.
9. **Optional, recent vs. full:** `curl -X DELETE localhost:8080/v1/transactions/txn_000005` (dated Oct 14), then click "Sync last 2 days": the row stays, because it's older than 2 days. `just sync --full` removes it. The worker log shows each job's mode and pages.
