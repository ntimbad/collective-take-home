# Plan 3: Recategorize (requirement 3)

## Goals (for the implementing AI)
**Depends on:** plan-0 (needs `vendor.update` and the category list). UI part needs plan-1.

**Deliver:**
- `PATCH /api/transactions/<id>` in `api/transactions/views.py`; logic in `api/transactions/recategorize.py` (view stays thin).
- React: inline category `<select>` in the transactions table with optimistic update, rollback and error toast; shared hook `useRecategorize` reused by the review inbox (plan-4).

**Acceptance:**
- `PATCH /api/transactions/txn_000004 {"category":"travel"}` -> 200 with the updated row; `curl localhost:8080/v1/transactions/txn_000004` shows `category: "travel"`; the local table matches the vendor's `updated_at`.
- `{"category":"nonsense"}` -> 400, vendor not called (assert in test with a fake vendor).
- `{"category": null}` -> 200, category becomes null in vendor and locally.
- Same category as current -> 200, vendor not called.
- Unknown id -> 404. Vendor error/timeout -> 502 with the vendor-style error shape, local row unchanged.
- Vendor 404 (deleted upstream) -> local row removed, response 404.
- The request to the vendor body is exactly `{"category": ...}` (nothing else).
- After a successful change in the UI, the list row, the summary and the review inbox all reflect it without a manual reload.

**Constraints:** write to the vendor first, local DB second; never write local state the vendor did not confirm.

**Out of scope:** editing `description`, bulk recategorize, undo (note as next step).

**Verify with:** backend tests with a fake vendor; manual UI check including stopping the vendor container mid-edit.


## Decisions (explicit, do not revisit without a reason)
| # | Decision | Why | Rejected alternative |
|---|----------|-----|----------------------|
| 3.1 | `PATCH /api/transactions/<id>` with body `{category}` | Partial update of one field | PUT of whole row |
| 3.2 | Validate against the fixed list ourselves; `null` allowed | Vendor accepts any string, even empty | Rely on the vendor to validate |
| 3.3 | Write-through: vendor first, local DB second, only from the vendor's response | Never store state the vendor did not confirm | Write local first, sync later |
| 3.4 | Vendor body is exactly `{"category": ...}` | Any other field gives a vendor 422 | Send the full row |
| 3.5 | Same category as current -> 200, no vendor call | Avoids pointless writes | Always call vendor |
| 3.6 | Vendor failure (timeout/5xx) -> 502 with vendor-style error, local row unchanged | Truthful state | 500 / partial local write |
| 3.7 | Vendor 404 -> delete local row, respond 404 | Row was deleted upstream | Keep stale row |
| 3.8 | Unknown local id -> 404 | Standard | Create it |
| 3.9 | Optimistic UI with rollback + toast; control disabled while in flight | Feels instant, still correct | Wait for the server before updating |
| 3.10 | After success, refetch list, summary and review inbox | "Shows up everywhere" | Rely on a manual reload |
| 3.11 | Last write wins; no optimistic concurrency | Vendor has no ETag/version. Documented in NOTES.md | Invent our own versioning |
| 3.12 | Only `category` editable; description, bulk edit and undo are out of scope | Time box | Build them |

## Requirement
A member can change a transaction's category. It is saved to Ledgerly and shows up everywhere.

## API: `PATCH /api/transactions/<id>`
Body: `{category: string | null}`.
1. Validate against the fixed category list (vendor accepts anything, so we must). `null` allowed to un-categorize.
2. 404 if the id is not in our table.
3. `PUT /v1/transactions/<id>` with ONLY `{category}` (any other field -> vendor 422).
4. On success, overwrite our local row with the vendor's response (vendor is source of truth), return it.
5. On vendor failure (timeout, 5xx, 404 because it was deleted): do not change local row; return a clear error. If 404, drop the local row.
- No-op when category is unchanged (skip the vendor call).

## "Shows up everywhere"
- Because list and summary both read the same local table, updating that row updates both.
- UI refetches the summary and the review inbox after a successful change.
- Vendor-side changes arrive on next sync; local row's `updated_at` comes from the vendor response.

## UI
- Inline category dropdown on each row (and in the review inbox).
- Optimistic update; roll back with a toast on failure.
- Disable the control while the request is in flight.
- Keyboard accessible (native select is fine).

## Edge cases
- Two tabs edit the same row: last write wins at the vendor; the next refetch shows the truth. Mention in notes; vendor has no ETag/version check so we cannot do optimistic concurrency.
- Pending rows can still be recategorized; the category may carry over when it posts (same id), but the vendor may change it. Sync reconciles.
- Vendor restart resets its state to seed: next sync overwrites local edits. Note this.

## Done when
- Change category -> vendor GET shows it, list shows it, summary reflects it.
- Vendor down -> error shown, row unchanged.
- Tests: valid change, invalid category (400), unchanged no-op, vendor failure leaves local unchanged, only `category` sent to vendor.
