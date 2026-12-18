# Plan 2: Monthly summary (requirement 2)

## Goals (for the implementing AI)
**Depends on:** plan-0 complete (plan-1 not required).

**Deliver:**
- `api/transactions/summary.py`: pure function `summarize(month: str) -> dict` using DB aggregation (no Python loops over all rows).
- `GET /api/summary?month=YYYY-MM` and `GET /api/summary/months`.
- React: `web/src/pages/Summary.tsx` with month picker, three headline numbers, category bars linking to `/transactions?category=...&from=...&to=...`.
- Rules section copied into `NOTES.md` draft.

**Decisions already made (do not revisit):**
- Income = credits with category `income` only.
- Refunds (credits in a non-income category) reduce that category's spend.
- Credits with null category are NOT income and NOT netted against spend; report them as `unclassified_credit_cents` and send them to the review inbox.
- Pending rows are included in totals and also reported in `pending_cents`.
- Negative category totals are shown, not clamped.

**Acceptance:**
- `GET /api/summary?month=2026-10` returns exactly: `spend_cents=35874`, `income_cents=850000`, `net_cents=814126`, `pending_cents=31275`, `uncategorized_cents=31275`, `by_category` containing meals 4599, software 0, uncategorized 31275 (include zero-spend categories that had activity).
- `month=2026-11` (no data) -> 200 with all zeros and empty `by_category`.
- `month=2026-13`, `month=abc`, missing month -> 400.
- Boundary test: rows dated `2026-10-01` and `2026-10-31` are in October; `2026-09-30` and `2026-11-01` are not.
- UI defaults to the latest month with data (October 2026) and shows `$358.74` spend, `$8,500.00` income.

**Constraints:** integer cents end to end; response shape fixed as in the API section below; the view contains no business logic.

**Out of scope:** multi-currency conversion, year view, charts library.

**Verify with:** `docker compose exec api python manage.py test transactions.tests.test_summary`; curl the October numbers above.


## Decisions (explicit, do not revisit without a reason)
| # | Decision | Why | Rejected alternative |
|---|----------|-----|----------------------|
| 2.1 | Income = credits with category `income` only | Explicit and explainable | Treat every credit as income |
| 2.2 | Refund (credit in non-income category) reduces that category's spend | Matches how members think about the Figma refund | Count refunds as income |
| 2.3 | Null-category credits are NOT income and NOT netted; reported as `unclassified_credit_cents` and sent to review inbox | Ambiguous (refund or income?); don't guess with money. My call, not the contract's | Count as income; net against spend |
| 2.4 | Uncategorized debits are their own bucket and count in spend | Total spend must be true even before categorizing | Exclude from spend |
| 2.5 | Pending rows are included in totals and also reported as `pending_cents` | Member sees what may still change | Exclude pending; hide the number |
| 2.6 | Negative category totals shown, not clamped | Clamping would make totals not add up | Clamp at 0 |
| 2.7 | Net = income - spend, integer cents everywhere | No float drift | Floats / Decimal |
| 2.8 | Month window = `[first day, first of next month)` on `posted_on` | No end-of-month bugs | `LIKE '2026-10%'` or last-day arithmetic |
| 2.9 | Empty month -> 200 with zeros; bad/missing month -> 400 | Empty is valid, malformed is not | 404 for empty month |
| 2.10 | Aggregation in the DB (`GROUP BY`), logic in `summary.py`, not in the view | Testable, fast | Python loop over all rows |
| 2.11 | UI defaults to latest month with data (October 2026), not today's month | Today is December; seed is October | Default to current calendar month |
| 2.12 | Category with activity but zero net spend still listed (software 0) | Shows the refund fully offset it | Hide zero rows |

## Requirement
Spend, income, and spend by category for a chosen month. Must expose `GET /api/summary?month=YYYY-MM`.

## Rules (write these in NOTES.md too)
- **Income** = credits with category `income`.
- **Spend** = debits, minus credits in non-income categories (refunds reduce the category they refund).
- **Uncategorized** is its own bucket and counts toward spend.
- **Pending** rows are included but reported separately (`pending_cents`), so the member sees how much may still change.
- Credits with null category: ambiguous (refund or income?). Treat as uncategorized credit, surface it in the review inbox, and do not count as income. Document this.
- Net = income - spend.
- All integer cents. No floats.

## Seed check (October 2026)
- Spend: 4599 + 2400 + 31275 - 2400 = 35874 -> $358.74
- Income: 850000 -> $8,500.00
- By category: meals 4599, software 0, uncategorized 31275
- Pending: 31275

## API
- `month` required, validated `YYYY-MM`, else 400.
- Group by `posted_on` string prefix / date range [first day, first of next month).
- Month with no data -> zeros, not an error.
- Response: `{month, spend_cents, income_cents, net_cents, pending_cents, uncategorized_cents, by_category: [{category, spend_cents}], last_synced_at, stale}`.
- Negative category totals (refund larger than spend in that month) are possible: show as-is, do not clamp. Explain in notes.
- Also expose `GET /api/summary/months` (months that have data) for the picker.

## UI
- Month picker defaults to the latest month with data (seed is October; today is December).
- Three headline numbers: Spend, Income, Net.
- Category list with proportional bars; click a category -> transactions page filtered to that category and month.
- "Uncategorized" row links to the review inbox.
- Empty month state.

## Done when
- Seed October numbers match above.
- Tests: refund nets against its category, null category bucket, empty month, pending reported, month boundaries (first and last day), bad month param, credit with null category.
