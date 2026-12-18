# Notes

## What I built, and the decisions I made
_TODO_

## My idea (#4)
_TODO: the problem, why it matters, how I'd know it worked._

## Where AI helped, and where it was wrong
_TODO: keep real examples as we go._

## What I'd do with another day
_TODO_

---

## Trade-offs worth discussing

### 1. Sync does not scale (the big one)

**What I built:** Postgres holds a copy of Ledgerly's data. Every sync does a full crawl: it fetches every page, upserts by `id`, and deletes rows Ledgerly no longer returns. A sync runs on startup, when the member clicks Refresh, and on read when the copy is older than 60s.

**Why it fits this exercise:** there are 5 rows and one member. The contract has no webhooks and no `updated_since` filter, and it sorts by `posted_on`, not `updated_at`. That means a full crawl is the only way to be sure we've caught every edit and deletion.

**Why it breaks at scale:**
- Each sync re-downloads a member's whole history. 10k transactions means about 100 requests, even when nothing changed.
- 1M active members syncing once a minute is about 17k syncs/s, or roughly 1.7M vendor requests/s. The vendor would rate-limit us long before that.
- Most syncs find no changes, so almost all of that work is wasted.
- Syncing inside a request makes page loads slow.

**What I'd do in a real product:**
1. Ask Ledgerly for **webhooks** and an **incremental change feed** (`updated_since` or a change cursor). This is the real fix.
2. Move sync into **background workers** (a queue), never inside a request.
3. **Schedule per member:** sync on webhook, on activity, or nightly, not on a fixed 60s timer.
4. Add **rate limiting and backoff** against the vendor.
5. Until the vendor adds those, use a **hybrid crawl**: crawl the recent pages often, since new and pending rows land there, and run a full crawl nightly. The cost is that edits to old rows show up late.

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

### 4. Pending transactions
Pending rows can post later with a different amount or merchant under the same `id`. Do we include them in the monthly summary? I include them and flag them. Leaving them out understates spend, and including them silently can show numbers that later change.

### 5. Concurrent edits
The vendor `PUT` has no version check, so two tabs editing the same row means the last write wins. We could compare `updated_at` before writing, but the vendor can't enforce that, so a race is still possible. We refetch after every write so the UI shows what Ledgerly actually stored.

### 6. Who owns the category list
Ledgerly accepts any string as a category. We define our own fixed list and validate writes against it. Open question: what should we show when the vendor sends a category outside our list? Today we normalize empty or whitespace to uncategorized. A real product needs a mapping layer. Also, `other` is a deliberate choice by the member, while `null` means nobody has looked at it yet.

### 7. Multiple members and auth
The contract has no concept of a member, just one shared list. A real product needs per-member vendor credentials, sync scoped to each member, and strict data isolation in our database. That is out of scope here, and it is the first thing I'd build next.

### 8. Freshness and the user experience
The data can be up to about 60s old, or older if the vendor is down. The UI shows "last synced" and a stale banner. Is that acceptable for a money app? For spending insights, probably yes. For anything involving balances or payments, it is not.
