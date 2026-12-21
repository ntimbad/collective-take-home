# Recategorize: design

## Intent
A member changes a transaction's category. The change is saved to Ledgerly and shows up everywhere: the list, the summary and the "To categorize" page. Categories drive the summary and tax prep, so the member must always know whether a change really saved.

## Goals, non-goals, anti-goals
**Goals**
- Change a category inline, from any row, in two clicks: pick, then Update.
- Saved to Ledgerly, and reflected on every page without a manual reload.
- A failed save says so, and can be retried.

**Non-goals**
- Editing `description`, bulk recategorize, undo.

**Anti-goals**
- The screen showing a category Ledgerly didn't save.
- A mistaken click changing a category with no chance to back out.

## Depends on
`2026-12-17-sync-design.md` (the vendor client and the category list). The UI needs `2026-12-17-transactions-page-design.md`.

## Constraints
| Constraint | Source | What we do |
|---|---|---|
| `PUT` accepts only `category` and/or `description`. Anything else returns 422. | contract | Send exactly `{"category": ...}`. |
| Ledgerly accepts any category string | vendor code | Validate against our list ourselves. `null` is allowed and un-categorizes the row. |
| `PUT` has no version check | vendor code | The last write wins. We refetch after every change, so the UI shows what Ledgerly stored. |

## Approaches
| Question | Options | Picked | Why |
|---|---|---|---|
| Which store do we write first? | Our table first, then Ledgerly, or Ledgerly first, then our table from its reply | **Ledgerly first** | Ledgerly is the source of truth. Writing ours first risks showing a category Ledgerly never stored. |
| When does the screen change? | Immediately (optimistic), or once Ledgerly confirms | **Once confirmed** | The member always knows whether the change reached Ledgerly. The cost is a short "Updating…" wait. |
| When do we save? | As soon as a category is picked, or on an explicit Update | **Explicit Update** | A slip on the dropdown doesn't change money data, and Cancel backs out. |
| `income` on a debit | Allow it and support negative income, or block it | **Block** | Money going out is almost never income. Negative income (refunding a client) is real but rare, and blocking prevents a confusing summary. |

## Design
**`PATCH /api/transactions/<id>`** with body `{category: string | null}`. The logic lives in `recategorize.py`, and the view stays thin.

| Situation | Response |
|---|---|
| Body isn't exactly `{"category": ...}` | 400. The vendor isn't called. |
| Category not in our list | 400. The vendor isn't called. |
| `income` on a debit | 400 ("Only money coming in can be income."). The vendor isn't called, and the UI doesn't offer it for debits. |
| Id not in our table | 404. |
| Same category as now | 200. The vendor isn't called. |
| Vendor succeeds | Overwrite the local row with the vendor's response and return 200 with that row. |
| Vendor returns 404 (deleted upstream) | Delete the local row and return 404. |
| Vendor timeout or error | 502 with the vendor's error code and a plain message. The local row is unchanged. |

**Shows up everywhere:** the list and the summary read the same local table, so updating one row updates both. Each page fetches on open, and a saved change fires an event that recounts the "To categorize" badge.

**UI** (`CategoryEditor` in `web/src/recategorize.tsx`, reused by the "To categorize" page):
- An inline native `<select>` on each row, with Uncategorized as the first option.
- Picking a category marks the row as edited, and **Update** and **Cancel** appear on that row.
- Update shows "Updating…" and disables the row. The row changes only after Ledgerly confirms, then shows "Updated" for a few seconds.
- If Ledgerly fails, the row keeps the member's choice and shows "Update failed. Ledgerly didn't save it, try again later." Pressing Update again retries. A vendor 404 says the transaction was deleted and disables the row.
- A recategorized row stays in the list even if it no longer matches the current filter, so it doesn't vanish mid-click. The next load applies the filter.

## Edge cases
| Case | Handling |
|---|---|
| Two tabs edit the same row | The last write wins at the vendor, and the next refetch shows the result. |
| Recategorizing a pending row | Allowed. When it posts under the same `id`, the next sync picks up whatever the vendor has. |
| Vendor down mid-edit | 502. The row keeps the member's choice with "Update failed", and Update retries. |
| A sync is running when the change saves | Sync skips rows written after its crawl started (see the sync spec). |

## Known limits
- **We don't know whether a category survives pending-to-posted.** The contract doesn't say. If a vendor reset it, the member's choice would disappear. See `NOTES.md` trade-off #9.

## Done when
- `PATCH /api/transactions/txn_000004 {"category":"travel"}` returns 200. `curl localhost:8080/v1/transactions/txn_000004` shows `travel`, and the local `updated_at` matches the vendor's.
- `{"category":"nonsense"}` returns 400, and the vendor isn't called.
- `{"category": null}` returns 200, and the row is null both at the vendor and locally.
- Sending the current category returns 200, and the vendor isn't called.
- A vendor error returns 502 and leaves the local row unchanged. A vendor 404 removes the local row.
- The body sent to the vendor is exactly `{"category": ...}`.
- In the UI, after a change, the list, the summary and the "To categorize" page all update without a manual reload.
