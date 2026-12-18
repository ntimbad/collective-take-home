# Plan 1: Transactions page (requirement 1)

## Goals (for the implementing AI)
**Depends on:** plan-0 complete.

**Deliver:**
- `GET /api/transactions` in `api/transactions/views.py`, wired in `config/urls.py` (replace the starter proxy view).
- A query-building function (separate from the view) that applies filters; unit tested directly.
- React: `web/src/pages/Transactions.tsx` (+ small components as needed), an API client module `web/src/api.ts`, and simple routing between pages (Transactions / Summary / Review). Keep `App.tsx` as the shell.

**Acceptance:**
- No params: returns all 5 seed rows, order txn_000001, 000002, 000003, then 000004 and 000005 (same date; id desc tiebreak gives 000005 first; assert exactly what the code does and keep it deterministic).
- `?category=software` -> 000003, 000005. `?category=uncategorized` -> 000004 only.
- `?from=2026-10-14&to=2026-10-21` -> 000003, 000004, 000005 (inclusive bounds).
- `?from=bad` or `from > to` -> 400 `{"error": {"code": "bad_request", "message": ...}}`.
- `limit=2` returns 2 rows and a `next_cursor`; following it returns the next rows with no overlap, no gaps.
- UI: changing a filter updates the table and the URL; reloading keeps the filters; empty / loading / error / stale states each visible (test by stopping the vendor and by filtering to nothing).

**Constraints:** amounts shown via `Intl.NumberFormat` from cents; no float arithmetic; no UI library required (plain CSS is fine).

**Out of scope:** sorting by columns, search box, bulk actions.

**Verify with:** backend tests; `curl` examples above; open http://localhost:5173 and exercise each filter.


## Decisions (explicit, do not revisit without a reason)
| # | Decision | Why | Rejected alternative |
|---|----------|-----|----------------------|
| 1.1 | Read from the local table, not the vendor | Filters in SQL; works when vendor is down | Proxy + filter in Python |
| 1.2 | `category=uncategorized` means `IS NULL` | NULL is the single definition of uncategorized | Magic string stored in DB |
| 1.3 | Unknown category value -> **400** | Typos surface instead of silently returning nothing | Empty result |
| 1.4 | `from`/`to` inclusive, `YYYY-MM-DD`, on `posted_on`; malformed or `from > to` -> 400 | Matches the "member's local date" meaning | Exclusive upper bound; timezone math |
| 1.5 | Order: `posted_on` desc, then `id` desc | Deterministic same-day ordering (so 000005 before 000004) | Order by vendor `updated_at` |
| 1.6 | Keyset cursor on `(posted_on, id)`, default limit 50, max 100 | Stable under inserts, unlike offset | Offset pagination |
| 1.7 | Each row includes `signed_amount_cents` (debit negative) | Client never guesses sign | Client derives from `direction` |
| 1.8 | Errors use the vendor-style shape `{"error": {"code", "message"}}` | One error format across the API | DRF default errors |
| 1.9 | Filters live in the URL query string | Reload and share safe | Component state only |
| 1.10 | Never sum across currencies; show the currency code | Avoid wrong totals | Assume USD |
| 1.11 | Plain CSS + `Intl.NumberFormat`, no UI library; simple client-side routing | Small footprint | Component library |
| 1.12 | Debit vs credit shown with sign and color, not color alone | Accessibility | Color only |

## Requirement
List a member's transactions; filter by category and date range. Must expose `GET /api/transactions`.

## API: `GET /api/transactions`
Query params: `category`, `from`, `to`, `status`, `limit`, `cursor`.
- `category=uncategorized` -> `category IS NULL`.
- `from` / `to` inclusive, compared on `posted_on` (member's local date). No timezone conversion.
- Validate dates (`YYYY-MM-DD`); `from > to` or malformed -> 400 with the vendor-style error shape.
- Unknown category -> empty result or 400 (pick one, document it).
- Order: `posted_on` desc, `id` desc as tiebreaker.
- Our own pagination with a stable keyset cursor (not offset).
- Response: `{results, next_cursor, last_synced_at, stale}`.
- Each row: all fields plus `signed_amount_cents` (negative for debit) so the client never guesses sign.

## UI
- Table: date, merchant, description, category, status, amount.
- Debit vs credit visually distinct (color plus sign, not color alone).
- "Pending" badge. "Uncategorized" shown as a distinct chip.
- Filters: category select (including Uncategorized), from/to date inputs, clear button.
- Filters live in the URL query string (reload and share safe).
- States: loading, empty ("No transactions match these filters" + clear), error with retry, stale banner.
- Money formatted from cents with `Intl.NumberFormat`; no float math.

## Edge cases to handle
- Same-day rows (tiebreak ordering stable).
- Non-USD currency: show the currency code; do not sum across currencies.
- Very long merchant/description text.

## Done when
- Filtering by category, date range, and both together works.
- Reload keeps filters.
- Tests: filter combinations, uncategorized filter, inclusive date bounds, bad params.
