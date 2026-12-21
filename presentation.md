# Ledger: what I built and why

A money app for self-employed members, on top of Ledgerly, a third-party bank-data vendor.

- **Four features:** transactions, monthly summary, recategorize, and my idea, "To categorize".
- **Underneath them all:** a sync that keeps a correct copy of Ledgerly's data.
- **Day two:** rebuilt the backend to hold up as data grows, and measured it.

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
| No webhooks, no "changed since" filter | A full crawl is the only way to see every change and delete. |
| The cursor is a plain offset (read in `vendor/server.py`) | Rows shift mid-crawl, so a row can be skipped or repeated. |
| Accepts any category string, including `""` | We own the category list and validate it ourselves. |

---

## Sync: the foundation

**Decision: keep a copy in Postgres instead of proxying every request.**
- *Why:* Ledgerly can't filter or sum, so a proxy would fetch every page on every request, and the app would go down with the vendor.
- *Cost:* staleness, which we show ("Synced 10:42 AM", stale banner).

**Why crawl every page?** We can't tell which rows changed without looking at them all:
- **Any row can change, on any page:** a pending row posts, a category is edited, the bank corrects an old row. Ledgerly has no "changed since" filter.
- **Any row can be deleted**, and a deletion leaves no trace. We only notice it by seeing what's missing.
- **New rows can land anywhere.** The list is sorted by `posted_on`, not arrival, and a row arriving today can be dated in the past (a new member's history, a late bank row).

**What is `posted_on`?** The contract only says "the member's local date". It doesn't say whether that's the purchase date or the settlement date, or what it holds while pending. It isn't when Ledgerly received the row, and there's no `created_at`. A question for the vendor.

How one sync works:
1. Crawl every page over one connection. Retry a failed page up to 3 times. If it still fails, change nothing.
2. Dedupe by `id`, since the offset cursor can repeat rows.
3. **Confirm each missing row** with `GET /v1/transactions/{id}`: 404 deletes, 200 keeps, any error keeps.
4. Write only rows that changed, compared field by field.
5. Skip rows the member changed while the crawl ran.

When it runs: on startup, on Refresh, and when a read finds the copy over 60s old. **A page load never waits for it:** it adds a job to a Postgres table, and a worker picks it up.

---

## Sync: the callouts

| Callout | Why it matters |
|---|---|
| **A clean crawl is not proof a row was deleted** | The offset cursor can skip a row that still exists. Deleting on absence would remove a real transaction. One `GET` per missing row fixes it, and normally nothing is missing. |
| **Sync can't undo a recategorize** | A crawl takes a snapshot, then writes. A category saved in between would be overwritten. We skip rows written after the crawl started, by Postgres's clock, because the worker and web server have their own. |
| **We compare content, not `updated_at`** | "Newer wins" never heals if the vendor's clock goes backwards. A real bug we hit. |
| **Page loads don't wait for Ledgerly** | With 10,000 transactions and an old copy: 401 ms before, 13 ms with the worker. |
| **Two unique indexes run the queue** | At most one job waiting and one running. 100 page loads add one job, and two workers can't crawl at once. |
| **A dead or stalled worker is safe** | Its lease expires and another worker retries. If the first one wakes up, it can't save: the rows and "job succeeded" commit together or not at all. |
| **One bad row doesn't stop the sync** | It's skipped, the member is told, and our last good copy stays. It must never look "missing", or we'd delete it. |
| **Vendor down: data stays, clearly marked** | Reads serve the copy with a stale banner. Never synced: "Couldn't load", not "No transactions". |

**The honest limit:** every sync still costs about N/100 vendor requests. The worker makes pages fast, not the crawl cheap. That doesn't scale to millions of members. The real fix is a change feed or webhooks from the vendor.

---

## Day two: holding up as data grows

The first version was built for 5 rows. Day two rebuilt the parts that break at scale, with numbers.

| Change | Measured |
|---|---|
| Sync in a **background worker**, jobs in Postgres | Page load, 10,000 rows: **401 ms → 13 ms** |
| **Leases**, rows saved with the job result | Killed the worker mid-crawl: retried, nothing lost |
| **Retries** with growing waits | Ledgerly down, then up: recovered with no click |
| **One clock** (Postgres) for "who saved last" | Web server clock 5 min off: lost a category before, safe now |
| **Malformed rows** skipped, member told | A row dated `2026-13-45`: sync succeeded, banner shown |
| List cursor uses the index | 1M rows, deep page: **133 ms → 0.085 ms** |
| `(category, posted_on, id)` index | 1M rows, `travel`: **22.9 ms → 0.2 ms**. Uncategorized: no change |
| "To categorize" **paged** | 50 a page. History counted in Postgres |

**Still true:** every sync makes about N/100 vendor requests. The worker makes pages fast, not the crawl cheap.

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

**Callout:** the cursor was correct but not index-friendly. Its `OR` condition made Postgres walk from the newest row: 133 ms for a deep page on 1M rows. Adding `posted_on <= p` brought it to 0.085 ms, and a test checks the query plan.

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
| 7 | Hybrid crawl assumed new rows land in recent pages | Onboarding brings old-dated rows. Hybrid is now a cost trade-off, not a fix. |
| 8 | Moving sync to a worker added a second clock, and the AI filed it as a "known limit" | Asked if a category saved mid-sync was still safe. Now one clock (Postgres), with a test. |
| 10 | Proposed an index for the category filter, including Uncategorized | Measured: 100× faster for `travel`, no change for Uncategorized |
| 11 | Background sync passed its own tests | A second AI review found the banner missing during an outage. Fixed with tests. |

Full detail in `NOTES.md`.

---

## What I'd do with another day

1. **Multiple members and auth.** Per-member credentials and strict data isolation. The biggest gap for a real product. The job queue would get one queue per member.
2. **Cut the crawling.** Per-member scheduling and a shared rate limit. Full crawls for new accounts, recent pages plus a nightly full crawl for established ones. Push the vendor for a change feed.
3. **Keep the member's category when a row posts.**
4. **Store suggestions** when a row arrives, not while the page loads. Measure them per tier. Add bulk accept and undo.
5. **UI tests.** The backend has 135; the frontend has none.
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
   - Click Refresh: "Couldn't get the latest from Ledgerly. Showing saved data."
   - Try an Update: "Update failed", and the category doesn't change.
   - `docker compose start vendor` afterwards.
7. **Optional, for paging:** `just seed 120`, then `just pages`. The October totals change after seeding, so show step 2 first.
8. **Optional, the worker:** `docker compose logs -f worker` in a second terminal, then click Refresh and watch the job run.
   - A malformed row: `curl -X POST localhost:8080/v1/transactions -d '{"account_id":"a","posted_on":"2026-13-45","amount_cents":1200,"direction":"debit","merchant":"Uber"}'`, then Refresh. The sync succeeds and the banner says 1 transaction couldn't be read. Delete it with `curl -X DELETE localhost:8080/v1/transactions/<id>` and Refresh again.
   - A crash: `docker compose kill worker` while a sync runs, then `docker compose start worker`. The job fails within 60 s and a retry succeeds.
