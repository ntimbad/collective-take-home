# Plan 0: Sync and data model

## Goal
Copy Ledgerly's transactions into Postgres, so the app can filter and summarize quickly and keeps working when Ledgerly is down. Ledgerly is the source of truth. Our table is a cache that can be rebuilt at any time.

## Depends on
Nothing. Every other plan depends on this one.

## Assumptions
| Assumption | Source | What we do |
|---|---|---|
| Ledgerly has no filtering or aggregation, only `limit` and `cursor` | contract | Keep a copy and filter and sum in SQL. |
| `id` is unique and stable | contract | Use it as the primary key. Upsert by `id`. |
| Money is integer cents, always positive, with `direction` giving the sign | contract | `BigIntegerField`. Never float. |
| `posted_on` is the member's local date | contract | `DateField`, no timezone conversion. |
| Rows change: pending posts under the same `id`, `PUT` edits `category`/`description`, `updated_at` changes | contract | Upsert overwrites the row. |
| Rows can be deleted | contract | Delete locally, but only after confirming (see Design). |
| The cursor is a plain offset into a list sorted by `posted_on` descending | vendor code | Rows added or removed mid-crawl shift the list, so a row can repeat or be skipped. Dedupe by `id`. Confirm before deleting. |
| Ledgerly accepts any category string, including `""` | vendor code | Normalize `null`, `""` and whitespace to `NULL`. |
| One member, no auth | our choice | Out of scope, and the contract has no concept of a member. |
| Category list: `meals, software, travel, office, taxes, other, income` | our choice | The contract doesn't define categories. `NULL` means uncategorized, and `other` is a real choice. Served by `GET /api/categories`. |
| Full crawl on every sync | our choice | The seed is tiny, and Ledgerly has no `updated_since` filter or webhooks. Doesn't scale (see limits). |

## Design

**Data model, `Transaction`:** the contract's fields plus `synced_at`. The primary key is the vendor `id`. Indexes on `posted_on`, `category` and `(posted_on, id)`. `SyncState` is a single row holding `last_synced_at` and `last_attempt_ok`.

**Sync (`sync.py`):**
1. Crawl every page (`limit=100`) until `next_cursor` is `null`, over one keep-alive connection. If any page fails, stop and change nothing.
2. Dedupe by `id`.
3. Treat local rows the crawl didn't return as candidates for deletion. Confirm each one with `GET /v1/transactions/{id}`:
   - `404`: really deleted, so delete it.
   - `200`: the crawl skipped it, so keep it and upsert the returned row.
   - Any other error: unsure, so keep it.
4. Compare each crawled row with our copy, field by field, and keep only new or changed rows. A quiet sync writes and locks nothing. We compare content rather than `updated_at`, so a difference in either direction is applied.
5. In one DB transaction, upsert the changed rows and delete only the confirmed ones. Lock those rows first, and skip any written locally since the crawl started (`synced_at`). Otherwise a recategorize saved mid-crawl (plan 3) would be overwritten by the older snapshot. We don't compare `updated_at`: if the vendor's timestamps ever went backwards, the row would never heal.

Steps 1 to 3 call the vendor before the transaction opens. Step 5 touches only the database.

**One sync at a time:** a Postgres advisory lock is held for the whole sync, across threads and processes. A lazy sync that finds it taken serves the cache instead of crawling twice, unless we have never synced, in which case it waits. Refresh and startup wait their turn. A sync that waited skips the crawl if the cache turned fresh meanwhile.

**When sync runs:** on API startup, on `POST /api/sync` (the Refresh button), and lazily when a read finds the cache older than 60s.

**Refresh button** (`web/src/refresh.tsx`, in the top bar on every page):
- It shows "Synced 10:42 AM". Any API response with `last_synced_at` updates it, so it also reflects the lazy sync.
- Clicking it disables it and shows "Refreshing…". On success, the current page refetches and the "To categorize" badge recounts.
- On a `502` it says "Couldn't reach Ledgerly. Showing saved data." and leaves the page as it is.
- The refetch remounts the page, so a category picked but not yet saved with Update is dropped. The member pressed Refresh, so we show Ledgerly's latest.

**When Ledgerly is down:** serve the cache with `stale: true` and `last_synced_at`. If we have never synced, `GET /api/transactions` returns `503 vendor_unavailable`, so the UI can say "couldn't load" instead of "no transactions". `POST /api/sync` returns `502` when the vendor fails. Only `vendor.py` talks to Ledgerly, with a 5s timeout and a typed `VendorError`.

## Edge cases
| Case | Handling |
|---|---|
| A page fails mid-crawl | Raise before touching the DB. Nothing changes, and the cache is marked stale. |
| The same row appears twice in a crawl | Dedupe by `id`. |
| The crawl skips a row that still exists | The confirmation `GET` returns 200, so we keep the row. |
| Confirmation times out | Keep the row. The next sync will check it again. |
| Two requests find the cache stale at once | The first takes the lock and crawls. The second serves the cache. |
| Ledgerly sends `""` for a category we store as `NULL` | Normalized before comparing, so it isn't counted as a change. |
| The member recategorizes during a crawl | The row was written after the crawl started, so sync skips it this time. The next sync refreshes it. |

## Out of scope / known limits
- **Scale:** a full crawl on every sync plus a 60s lazy refresh won't work for millions of members. The fix is webhooks or an incremental feed from the vendor, plus background workers. See `NOTES.md` #1.
- **Mass deletes:** each candidate costs one GET. Cap it per sync if thousands of rows are deleted upstream.
- Auth, multiple members, incremental sync.

## Done when
- `docker compose up --build` on a clean volume gives 5 rows with no manual step.
- Syncing twice still gives 5 rows. The second sync returns `upserted == 0` and `deleted == 0`.
- `curl -X DELETE localhost:8080/v1/transactions/txn_000005`, then `POST /api/sync`, removes the row locally.
- With the vendor stopped, reads return cached rows with `stale: true`. With no cache, they return `503`.
- In the UI, after `curl -X DELETE localhost:8080/v1/transactions/txn_000005`, clicking Refresh removes the row without a page reload, and the "Synced" time updates. With the vendor stopped, Refresh shows "Couldn't reach Ledgerly" and the rows stay.
- These tests pass: idempotent upsert, field update, confirmed delete (404), skipped row kept (200), unsure row kept (error), no confirmation calls when nothing is missing, failed crawl changes nothing, normalization, dedupe, and stale cache served.

- These tests also pass: unchanged sync writes nothing, only the changed row is written, a change with the same `updated_at` is applied, a lazy sync skips while another holds the lock, and a crawl of 3 pages uses 1 TCP connection (against a local HTTP/1.1 server).

Run: `docker compose exec api python manage.py test transactions`
