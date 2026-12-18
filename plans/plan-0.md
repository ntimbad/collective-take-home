# Plan 0: Base (sync + data model)

## Goals (for the implementing AI)
**Deliver:**
- A Django app `api/transactions/` (registered in `config/settings.py` INSTALLED_APPS) with the `Transaction` model + migration.
- `api/transactions/vendor.py`: the only module that talks to Ledgerly (`list_all()`, `get(id)`, `update(id, fields)`), with timeouts and a typed `VendorError`.
- `api/transactions/sync.py`: `sync_transactions()` returning `{upserted, deleted, seen}`.
- `api/transactions/categories.py`: the single category list constant.
- `POST /api/sync`, `GET /api/categories`; startup/lazy sync as described below.
- Tests in `api/transactions/tests/`.

**Acceptance (all must be true):**
- `docker compose up --build` on a clean volume -> `Transaction` table has 5 rows with no manual step.
- Running sync twice leaves 5 rows, `deleted == 0` the second time.
- After `curl -X DELETE localhost:8080/v1/transactions/txn_000005` and a sync, that row is gone locally.
- A crawl that raises mid-way (simulated in a test) deletes nothing.
- With the vendor container stopped, read endpoints still return cached rows with `stale: true`.

**Constraints:**
- Do not touch `vendor/`. Money is integer cents. No new libraries unless necessary (stdlib `urllib` is already used; `requests` is fine if added to `requirements.txt`).
- Only `vendor.py` may import/use the vendor URL (`settings.VENDOR_URL`).

**Out of scope:** auth, multiple members, background workers/celery, incremental sync.

**Verify with:** `docker compose exec api python manage.py test transactions` and the curl checks above.


## Decisions (explicit, do not revisit without a reason)
| # | Decision | Why | Rejected alternative |
|---|----------|-----|----------------------|
| 0.1 | Mirror vendor data into Postgres (cache), vendor stays source of truth | Vendor has no filter/aggregate; offset cursor makes proxy crawling costly | Pure proxy; making Postgres the source of truth |
| 0.2 | Primary key = vendor `id` (string) | Makes upsert idempotent, no mapping table | Own autoincrement id + unique vendor id |
| 0.3 | Money = `BigIntegerField` cents, never float/Decimal | Contract is integer cents | Decimal dollars |
| 0.4 | `posted_on` stored as `DateField` with no timezone conversion | Contract says it is already the member's local date | Convert to UTC datetime |
| 0.5 | Full crawl every sync (limit=100), no incremental | Seed is tiny; vendor has no `updated_since` filter | Incremental sync (note as next step) |
| 0.6 | Delete unseen rows only after a complete crawl, in one DB transaction | A partial crawl must never wipe data | Delete as we go; never delete |
| 0.7 | Dedupe by `id` within a crawl | Offset cursor can repeat rows if the list shifts | Trust the vendor |
| 0.8 | Normalize category null / "" / whitespace -> NULL | Vendor accepts any string, empty included | Treat "" as its own category |
| 0.9 | Sync triggers: startup, `POST /api/sync`, lazy resync when cache older than 60s | No worker infra needed; stays fresh enough | Celery/cron; sync on every request |
| 0.10 | Vendor down -> serve cache with `stale: true`; empty cache + down -> clear error | Member can still see data | 500 on any vendor failure |
| 0.11 | Single module `vendor.py` talks to Ledgerly; 5s timeout; typed `VendorError` | One place to mock in tests and to change | Calls scattered in views |
| 0.12 | Category list is one backend constant served by `GET /api/categories`; NULL = uncategorized; `other` is a real category | Frontend and validation never drift | Hard-code in React; use "other" as uncategorized |
| 0.13 | Single member for now, no auth | Out of scope for the exercise; note in NOTES.md | Build auth |

Everything else depends on this. Build it first.

## Goal
Mirror Ledgerly's transactions into Postgres so we can filter, aggregate and serve fast, and keep working if the vendor is down.

## Why sync instead of proxy
- Vendor has no filters, no aggregation, and an offset-based cursor.
- Filtering and summing across a proxy means crawling every page on every request.
- Postgres is already in the stack.
- The vendor is the source of truth; our table is a cache that can be rebuilt.

## Data model: `Transaction`
Mirror the contract fields: `id` (PK, vendor id), `account_id`, `posted_on` (DateField), `amount_cents` (BigInteger), `direction`, `currency`, `merchant`, `category` (nullable), `description`, `status`, `updated_at` (vendor timestamp). Add `synced_at`.
- Indexes: `posted_on`, `category`, `(posted_on, id)`.
- Never use floats for money.

## Sync function
1. Crawl `/v1/transactions?limit=100`, follow `next_cursor` until `null`.
2. Upsert every row by `id`.
3. Delete local rows whose `id` was not seen in the full crawl (vendor `DELETE` exists). Only do this if the crawl completed; a partial crawl must never delete.
4. Normalize: `category` null / empty / whitespace -> `NULL`.
5. Dedupe within a crawl by `id` (offset cursor can repeat rows if the vendor list shifts mid-crawl).
6. Run the whole thing in one DB transaction.

## When it runs
- On API startup (management command / app ready hook).
- `POST /api/sync` (Refresh button).
- Read endpoints call a cheap staleness check (for example, resync if older than 60s) but never fail if the vendor is down.

## Failure behavior
- Vendor down or timeout: serve cached data, return `last_synced_at` and `stale: true`.
- Empty cache plus vendor down: clear error state in the UI, not a stack trace.
- Timeouts on every vendor call (starter uses 5s).

## Categories
Fixed list in one place (backend constant, exposed via `GET /api/categories`): `meals, software, travel, office, taxes, other, income`. Uncategorized is `NULL`, not a category value. `other` is not uncategorized.

## Done when
- `docker compose up --build` from clean gives a populated table.
- Sync twice -> no duplicates.
- Edit/delete a row in vendor (curl) -> sync reflects it.
- Tests: upsert, delete reconciliation, partial crawl does not delete, normalization.
