# Plan 3: Recategorize

## Goal
A member changes a transaction's category in one click. The change is saved to Ledgerly and shows up everywhere: the list, the summary and the review inbox.

## Depends on
Plan 0 (`vendor.update` and the category list). The UI part needs plan 1.

## Assumptions
| Assumption | Source | What we do |
|---|---|---|
| `PUT` accepts only `category` and/or `description`. Anything else returns 422. | contract | Send exactly `{"category": ...}`. |
| Ledgerly accepts any category string | vendor code | Validate against our list ourselves. `null` is allowed and un-categorizes the row. |
| Ledgerly is the source of truth | our choice | Write to the vendor first, then update the local row **from the vendor's response**. Never store something the vendor didn't confirm. |
| `PUT` has no version check | vendor code | The last write wins. We refetch after every change so the UI shows what Ledgerly actually stored. |

## Design

**`PATCH /api/transactions/<id>`** with body `{category: string | null}`. The logic lives in `recategorize.py` and the view stays thin.

| Situation | Response |
|---|---|
| Body isn't exactly `{"category": ...}` | 400. The vendor isn't called. |
| Category not in our list | 400. The vendor isn't called. |
| Id not in our table | 404. |
| Same category as now | 200. The vendor isn't called. |
| Vendor succeeds | Overwrite the local row with the vendor's response and return 200 with that row. |
| Vendor returns 404 (deleted upstream) | Delete the local row and return 404. |
| Vendor timeout or error | Return 502 with the vendor's error code and a plain message for the member. The local row is unchanged. |

**"Shows up everywhere":** the list and the summary both read the same local table, so updating one row updates both. Each page fetches on open, so the summary (and the inbox in plan 4) shows the change without a manual reload.

**UI** (`web/src/recategorize.tsx`: `useRecategorize`, `CategorySelect`, `Toast`; reused by the review inbox in plan 4):
- An inline native `<select>` on each row, with Uncategorized as the first option.
- The change shows immediately, rolls back with a toast if it fails, and the control is disabled while the request is in flight. A vendor 404 removes the row and says so.
- A recategorized row stays in the list even if it no longer matches the current filter, so it doesn't vanish mid-click. The next load applies the filter.

## Edge cases
| Case | Handling |
|---|---|
| Two tabs edit the same row | The last write wins at the vendor, and the next refetch shows the result. |
| Recategorizing a pending row | Allowed. When it posts under the same `id`, the next sync picks up whatever the vendor has. |
| Vendor down mid-edit | 502, the UI rolls back, and a toast explains what happened. |

## Out of scope
Editing `description`, bulk recategorize, undo.

## Done when
- `PATCH /api/transactions/txn_000004 {"category":"travel"}` returns 200. `curl localhost:8080/v1/transactions/txn_000004` shows `travel`, and the local `updated_at` matches the vendor's.
- `{"category":"nonsense"}` returns 400, and the vendor isn't called.
- `{"category": null}` returns 200, and the row is null both at the vendor and locally.
- Sending the current category returns 200, and the vendor isn't called.
- A vendor error returns 502 and leaves the local row unchanged. A vendor 404 removes the local row.
- The body sent to the vendor is exactly `{"category": ...}`.
- In the UI, after a change, the list, the summary and the inbox all update without a manual reload.
