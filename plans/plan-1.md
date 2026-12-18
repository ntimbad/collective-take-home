# Plan 1: Transactions page

## Goal
A member sees all their transactions and can filter them by category and date range. The filters survive a reload and can be shared as a link.

## Depends on
Plan 0.

## Assumptions
| Assumption | Source | What we do |
|---|---|---|
| `posted_on` is the member's local date | contract | Date filters compare `posted_on` directly, with no timezone math. |
| `category: null` means uncategorized | contract | `?category=uncategorized` matches `IS NULL`. It's never stored as a string. |
| Amounts are positive, with `direction` giving the sign | contract | Each row includes `signed_amount_cents` (negative for a debit), so the client never guesses. |
| Currency is expected to be USD | contract | Show the currency code. Never sum across currencies. |
| An unknown category is a typo, not an empty result | our choice | Return 400 so the mistake is visible. |
| Same-day order must be stable | our choice | Sort by `posted_on` descending, then `id` descending. |

## Design

**`GET /api/transactions`** reads only from the local table. The filter logic lives in a query function, separate from the view.

| Param | Meaning |
|---|---|
| `category` | One of our categories, or `uncategorized`. Anything else returns 400. |
| `from`, `to` | Inclusive `YYYY-MM-DD` dates on `posted_on`. A malformed date or `from > to` returns 400. |
| `status` | `pending` or `posted`. |
| `limit`, `cursor` | Keyset cursor on `(posted_on, id)`. Default limit 50, max 100. A keyset cursor stays stable when rows are inserted, unlike the vendor's offset cursor. |

Response: `{results, next_cursor, last_synced_at, stale}`. Errors use the vendor's shape, `{"error": {"code", "message"}}`, so the API has one error format.

**UI** (`web/src/pages/Transactions.tsx`, `web/src/api.ts`, `web/src/styles.css`; `App.tsx` renders the page, and plan 2 adds a nav):
- Table columns: date, merchant, description, category, status, amount.
- Debits and credits differ by sign **and** color, not color alone.
- Pending rows get a badge, and uncategorized rows show a distinct chip.
- Filters: a category select that includes Uncategorized, from and to dates, and a Clear button. All filters live in the URL (back/forward restores them).
- A "Load more" button follows `next_cursor`.
- States: loading, empty ("No transactions match these filters" with a Clear button), error with retry, and a stale banner.
- Money is formatted from cents with `Intl.NumberFormat`. Plain CSS, no UI library.

## Edge cases
| Case | Handling |
|---|---|
| Two rows on the same date | The `id` tiebreak keeps the order fixed (`000005` before `000004`). |
| Non-USD row | Show its currency code. Don't add it to USD totals. |
| Very long merchant or description | Truncate in the table, with the full text on hover. |
| Filters match nothing | Empty state with a Clear button. |

## Out of scope
Column sorting, a search box, bulk actions.

## Done when
- No params: rows in the order `000001, 000002, 000003, 000005, 000004`.
- `?category=software` returns `000003` and `000005`. `?category=uncategorized` returns only `000004`.
- `?from=2026-10-14&to=2026-10-21` returns `000003`, `000004` and `000005` (bounds are inclusive).
- `?from=bad`, `from > to` and `?category=nonsense` each return 400 with the error shape.
- `limit=2` returns 2 rows and a `next_cursor`. Following the cursors returns every row once, with no overlap or gaps.
- In the UI, a filter change updates both the table and the URL, and a reload keeps the filters. The empty, loading, error and stale states can each be triggered (stop the vendor, or filter to nothing).
