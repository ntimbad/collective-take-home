# Transactions page: design

## Intent
A member sees all their transactions and narrows them by category and date range, to answer questions like "what did I spend on travel in October?". The filters survive a reload and can be shared as a link.

## Goals, non-goals, anti-goals
**Goals**
- Filter by category (including Uncategorized), date range and status.
- Page through any number of rows without skips or repeats.
- Clear loading, empty, error and stale states.

**Non-goals**
- Column sorting, a search box, bulk actions.

**Anti-goals**
- A typo in a filter quietly returning "no results".
- Paging that skips or repeats a row when the list changes.
- Telling debits from credits by color alone.

## Depends on
`2026-12-17-sync-design.md` (the local table).

## Constraints
| Constraint | Source | What we do |
|---|---|---|
| `posted_on` is the member's local date | contract | Date filters compare `posted_on` directly, with no timezone math. |
| `category: null` means uncategorized | contract | `?category=uncategorized` matches `IS NULL`. It's never stored as a string. |
| Amounts are positive, with `direction` giving the sign | contract | Each row includes `signed_amount_cents` (negative for a debit), so the client never guesses. |
| Currency is expected to be USD | contract | Show the currency code. Never sum across currencies. |

## Approaches
| Question | Options | Picked | Why |
|---|---|---|---|
| Where do we filter? | In the browser over every row, or in SQL | **SQL** | The browser would need every row up front, which breaks at real sizes. |
| How do we page? | Offset (`?page=3`), or a keyset cursor on `(posted_on, id)` | **Keyset** | An offset skips or repeats rows when rows are added or deleted between pages, the same flaw as Ledgerly's cursor. A keyset cursor marks a place in the sort order, so it stays put. |
| Where do filters live? | Component state, or the URL | **URL** | A reload keeps them, back and forward restore them, and a filtered view can be shared as a link. |

## Design
**`GET /api/transactions`** reads only from the local table. The filter logic lives in `queries.py`, separate from the view.

| Param | Meaning |
|---|---|
| `category` | One of our categories, or `uncategorized`. Anything else returns 400. |
| `from`, `to` | Inclusive `YYYY-MM-DD` dates on `posted_on`. A malformed date or `from > to` returns 400. |
| `status` | `pending` or `posted`. |
| `limit`, `cursor` | Default limit 50, max 100. The cursor is the last row's `(posted_on, id)`, base64-encoded, so its format can change without breaking clients. |

- **Order:** `posted_on` descending, then `id` descending, so same-day rows keep a fixed order.
- **Deep pages:** the cursor filter is `posted_on <= p AND (posted_on < p OR (posted_on = p AND id < x))`. The first part is redundant, but Postgres can't start an index scan from an `OR`. On a 1M-row copy it took one deep page from 133 ms (793,000 rows discarded) to 0.085 ms (200 discarded).
- **Next page:** we fetch `limit + 1` rows to know whether there's more, so no `COUNT`.
- **Response:** `{results, next_cursor, last_synced_at, stale}`.
- **Errors** use the vendor's shape, `{"error": {"code", "message"}}`, so the API has one error format.

**UI** (`web/src/pages/Transactions.tsx`):
- Table columns: date, merchant, description, category, status, amount.
- Debits and credits differ by sign **and** color.
- Pending rows get a badge, and uncategorized rows show a distinct chip.
- Filters: a category select that includes Uncategorized, from and to dates, and a Clear button.
- A "Load more" button follows `next_cursor`.
- States: loading, empty ("No transactions match these filters" with a Clear button), error with retry, and a stale banner.
- Money is formatted from cents with `Intl.NumberFormat`. Plain CSS, no UI library.

## Edge cases
| Case | Handling |
|---|---|
| Two rows on the same date | The `id` tiebreak keeps the order fixed (`000005` before `000004`). |
| A row is added or deleted between pages | The cursor is a position in the sort order, so no row is skipped or repeated. |
| Non-USD row | Show its currency code. Don't add it to USD totals. |
| Very long merchant or description | Truncate in the table, with the full text on hover. |
| Filters match nothing | Empty state with a Clear button. |

## Known limits
- **A pending row whose `posted_on` changes while someone is paging** can move behind the cursor and be missed until the next load.

## Done when
- No params: rows in the order `000001, 000002, 000003, 000005, 000004`.
- `?category=software` returns `000003` and `000005`. `?category=uncategorized` returns only `000004`.
- `?from=2026-10-14&to=2026-10-21` returns `000003`, `000004` and `000005` (bounds are inclusive).
- The query plan for a cursor page has `Index Cond: (posted_on <= ...)`, so it starts at the cursor's day.
- `?from=bad`, `from > to` and `?category=nonsense` each return 400 with the error shape.
- `limit=2` returns 2 rows and a `next_cursor`. Following the cursors returns every row once, with no overlap or gaps.
- In the UI, a filter change updates both the table and the URL, and a reload keeps the filters. The empty, loading, error and stale states can each be triggered (stop the vendor, or filter to nothing).
