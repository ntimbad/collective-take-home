# Interview gotchas

## Traps in the vendor contract
| Trap | Handle by |
|---|---|
| Pagination (starter reads only first 50) | Follow `next_cursor` to `null` |
| No server-side filtering | Sync into Postgres, filter there |
| Cursor is an offset | Upsert by id; drop duplicates; do not trust one pass for deletes unless crawl completed |
| Rows change (pending -> posted, same id) | Upsert by id |
| Rows get deleted | Reconcile local rows after full crawl |
| Refund is a credit in a spend category | Net against category; only `income` credits are income |
| `category` null | "Uncategorized" bucket and the "To categorize" page |
| Vendor accepts any category string and `""` | Normalize on sync; validate on write |
| PUT accepts only `category` / `description` | Send only what changed |
| Money | Integer cents everywhere |
| `posted_on` is member-local | Never convert timezones; month = date range |
| Vendor state is in memory | Treat local DB as cache; restart resets |
| Seed is October, today is December | Default month = latest with data |

## Questions they will likely ask (have an answer)
- Why sync instead of proxy? (No filters/aggregation; speed; resilience; trade-off is staleness.)
- What if the vendor is down? (Serve cache, stale banner; writes fail loudly, local unchanged.)
- 100k transactions? (Indexes, keyset pagination, SQL aggregation, incremental sync; full crawl is the weak point and the vendor has no updated-since filter.)
- Why is the refund handled that way? (It reverses a purchase; counting as income overstates earnings.)
- A credit with null category: income or refund? (Not income by default; goes to review.)
- Pending rows in the summary? (Included, flagged; say why.)
- Two tabs edit the same row? (Last write wins; no version check at vendor; refetch shows truth.)
- How do you get fresh data without clicking Refresh? (Scheduled sync; webhooks if vendor offered them.)
- Is `other` uncategorized? (No: explicit choice vs. nobody looked.)
- Why not auto-apply suggestions? (Silent wrong numbers; member stays in control.)
- Why not LLM first? (Cost, privacy, nondeterminism; history/rules cover most cases.)
- What would you cut / do next? (Auth/multi-member, incremental sync, tests for UI, webhook, split categories.)

## Demo tips
- Demo as the member: "find uncategorized spending and fix it", then show the summary change.
- Show failure states (stop the vendor container) deliberately; it shows you thought about it.
- Know where every number in the summary comes from (October: spend $358.74, income $8,500.00).
- Run `docker compose up --build` from a clean state before leaving.
- Be ready to say where AI was wrong. Keep a real example as you go.

## Known limitations to state up front
- Single member, no auth.
- Vendor restart wipes edits.
- Full re-crawl each sync.
- Suggestions are heuristics.
