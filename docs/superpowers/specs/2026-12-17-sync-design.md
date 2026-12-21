# Sync and data model: design

## Intent
Copy Ledgerly's transactions into Postgres, so the app can filter and summarize quickly and keeps working when Ledgerly is down. Every other feature reads this copy, so it has to stay correct as rows are added, changed and deleted upstream.

## Goals, non-goals, anti-goals
**Goals**
- Ledgerly stays the source of truth. Our table is a cache that can be rebuilt at any time.
- Every edit, pending-to-posted change and deletion at Ledgerly reaches our copy.
- When Ledgerly is down, the member still sees their data, clearly marked as stale.
- The member can ask for the latest data at any time (Refresh).

**Non-goals**
- Auth and multiple members. The contract has no concept of a member.
- Incremental sync. The contract offers nothing to sync from (see Constraints).

**Anti-goals**
- Deleting a transaction that still exists at Ledgerly.
- Showing "no transactions" when the truth is "we couldn't reach Ledgerly".
- A sync quietly undoing a category the member just saved.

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
| When does sync run? | A background schedule, or on startup, on Refresh, and lazily on read | **On startup, Refresh, and read** | It's enough for one member and needs no worker process. It doesn't scale (see Known limits). |

## Design
**Data model:** `Transaction` holds the contract's fields plus `synced_at` (set on every local write). Indexes on `posted_on`, `category` and `(posted_on, id)`. `SyncState` is a single row with `last_synced_at` and `last_attempt_ok`.

**Our category list:** `meals, software, travel, office, taxes, other, income`, served by `GET /api/categories`. The contract doesn't define categories. `NULL` means uncategorized, and `other` is a real choice.

**Sync (`sync.py`):**
1. Crawl every page over one keep-alive connection until `next_cursor` is `null`. If any page fails, stop and change nothing.
2. Dedupe by `id`.
3. Confirm each local row the crawl didn't return:
   - `404`: really deleted, so delete it.
   - `200`: the crawl skipped it, so keep it and upsert the returned row.
   - Any other error: unsure, so keep it.
4. Compare each crawled row with our copy, field by field, and keep only new or changed rows. A sync with nothing new writes and locks nothing. Comparing content rather than `updated_at` applies a difference in either direction.
5. In one DB transaction, lock the changed rows, skip any written locally since the crawl started, upsert the rest and delete the confirmed ones.

Steps 1 to 3 call the vendor before the transaction opens. Step 5 touches only the database.

**One sync at a time:** a Postgres advisory lock is held for the whole sync, across threads and processes. A lazy sync that finds it taken serves the cache instead of crawling twice. The exception is when we have never synced: then it waits. Refresh and startup wait their turn. A sync that waited skips the crawl if the cache turned fresh meanwhile.

**Lazy sync:** a read syncs first when the last successful sync is older than 60s or the last attempt failed.

**Refresh button** (`web/src/refresh.tsx`, in the top bar on every page):
- It shows "Synced 10:42 AM". Any API response with `last_synced_at` updates it, so it also reflects the lazy sync.
- Clicking it disables it and shows "Refreshing…". On success, the current page refetches and the "To categorize" badge recounts.
- On a `502` it says "Couldn't reach Ledgerly. Showing saved data." and leaves the page as it is.
- The refetch remounts the page, so a category picked but not yet saved with Update is dropped. The member pressed Refresh, so we show Ledgerly's latest.

**When Ledgerly is down:** reads serve the cache with `stale: true` and `last_synced_at`. If we have never synced, `GET /api/transactions` returns `503 vendor_unavailable`, so the UI can say "couldn't load" instead of "no transactions". `POST /api/sync` returns `502`. Only `vendor.py` talks to Ledgerly, with a 5s timeout and a typed `VendorError`.

## Edge cases
| Case | Handling |
|---|---|
| A page fails mid-crawl | Raise before touching the DB. Nothing changes, and the cache is marked stale. |
| The same row appears twice in a crawl | Dedupe by `id`. |
| The crawl skips a row that still exists | The confirmation `GET` returns 200, so we keep the row. |
| Confirmation times out | Keep the row. The next sync checks it again. |
| Two requests find the cache stale at once | The first takes the lock and crawls. The second serves the cache. |
| Ledgerly sends `""` for a category we store as `NULL` | Normalized before comparing, so it isn't counted as a change. |
| The member recategorizes during a crawl | The row was written after the crawl started, so sync skips it this time. The next sync refreshes it. |

## Known limits
- **Scale:** every sync costs about N/100 vendor requests, even when nothing changed, and the lazy sync runs inside a request. The fix is webhooks or an incremental feed from the vendor, plus background workers. See `NOTES.md` trade-off #1.
- **Mass deletes:** each missing row costs one `GET`. Cap it per sync if thousands of rows are deleted upstream.
- **While Ledgerly hangs**, each read waits up to the 5s timeout before serving the cache.

## Done when
- `docker compose up --build` on a clean volume gives 5 rows with no manual step.
- Syncing twice still gives 5 rows. The second sync returns `upserted == 0` and `deleted == 0`.
- `curl -X DELETE localhost:8080/v1/transactions/txn_000005`, then `POST /api/sync`, removes the row locally.
- With the vendor stopped, reads return cached rows with `stale: true`. With no cache, they return `503`.
- In the UI, after deleting a row at Ledgerly, clicking Refresh removes it without a page reload, and the "Synced" time updates. With the vendor stopped, Refresh shows "Couldn't reach Ledgerly" and the rows stay.
- These tests pass:
  - idempotent upsert, field update, normalization, dedupe
  - confirmed delete (404), skipped row kept (200), unsure row kept (error), no confirmation calls when nothing is missing
  - failed crawl changes nothing, stale cache served
  - unchanged sync writes nothing, only the changed row is written, a change with the same `updated_at` is applied
  - a lazy sync skips while another holds the lock
  - a crawl of 3 pages uses 1 TCP connection (against a local HTTP/1.1 server)

Run: `docker compose exec api python manage.py test transactions`
