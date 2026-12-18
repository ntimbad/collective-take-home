# Plan 2: Monthly summary

## Goal
For a chosen month, a member sees what they spent, what they earned, and where the money went by category. Every number is explainable.

## Depends on
Plan 0. Plan 1 is needed only for the links into the filtered transactions page.

## Assumptions
| Assumption | Source | What we do |
|---|---|---|
| A credit is income **or** a refund | contract | Only credits with category `income` count as income. |
| Money going out is never income | our choice | Plan 3 refuses `income` on a debit. A debit already marked income at the vendor is counted as spend in an "income" bar. |
| A refund is a credit in a spend category | our choice | It reduces that category's spend. Counting it as income would overstate earnings. |
| A credit with a `null` category is ambiguous | our choice | It's neither income nor netted against spend. We report it as `unclassified_credit_cents` and send it to the "To categorize" page (plan 4). We don't guess with money. |
| Uncategorized debits are real spend | our choice | They get their own bucket and count toward total spend. |
| Pending rows may still change | contract | Include them in totals. Report `pending_spend_cents` and `pending_income_cents`, so the UI can say which number may change. |
| `posted_on` is the member's local date | contract | A month is `[first day, first day of next month)` on `posted_on`. |
| The seed is from October 2026, but today is December | vendor code | The UI defaults to the latest month with data, not the current month. |

## Design

**Rules:**
- Income = credits in `income`.
- Spend = debits minus refunds, which are credits in non-income categories.
- Net = income minus spend.
- Integer cents everywhere. Only USD rows are summed, since we never add across currencies.
- A category total can be negative when a refund is bigger than that month's spend. We show it rather than clamping it at 0, so the totals still add up.

**`GET /api/summary?month=YYYY-MM`**: the logic lives in `summary.py` as `summarize(month)`, using DB `GROUP BY`. The view holds no logic.

```
{month, spend_cents, income_cents, net_cents, pending_spend_cents, pending_income_cents, uncategorized_cents,
 unclassified_credit_cents, by_category: [{category, spend_cents}], last_synced_at, stale}
```
- A missing or malformed `month` returns 400. A month with no data returns 200 with zeros.
- `by_category` is sorted by spend, largest first. Uncategorized is `category: null`.
- Categories that had activity are listed even when they net to 0 (software is 0 after the Figma refund), because it shows the refund fully offset the spend.

**`GET /api/summary/months`** returns the months that have data, for the picker.

**UI** (`web/src/pages/Summary.tsx` at `/summary`; `App.tsx` has a two-link nav using `pushState`, no router library):
- A month picker that defaults to the latest month with data. The month lives in the URL (`?month=`).
- Three headline numbers: Spend, Income and Net. A pending note sits inside the tile it affects ("incl. $312.75 pending" under Spend), and Net says it may change while anything is pending. A banner appears when money in has no category.
- Category bars. Clicking one opens the transactions page filtered to that category and month. Uncategorized opens the "To categorize" page (plan 4).
- Empty-month, loading, error-with-retry and stale states.

## Edge cases
| Case | Handling |
|---|---|
| Rows on the first and last day of the month | Included. Rows dated `09-30` and `11-01` are excluded. |
| A refund bigger than the month's spend | A negative category total, shown as-is. |
| A credit with a `null` category | Goes into `unclassified_credit_cents`, not income. |
| `month=2026-13`, `abc`, or missing | 400. |

## Out of scope
Currency conversion, a year view, a charting library.

## Done when
- `GET /api/summary?month=2026-10` returns `spend_cents=35874`, `income_cents=850000`, `net_cents=814126`, `pending_spend_cents=31275`, `pending_income_cents=0`, `uncategorized_cents=31275`, and `by_category` with meals 4599, software 0 and uncategorized 31275.
  - Spend check: 4599 + 2400 + 31275 − 2400 = 35874.
- `month=2026-11` returns 200 with all zeros and an empty `by_category`.
- Tests pass for: refund netting, the null-category credit, month boundaries, an empty month, pending reported, and a bad month.
- The UI opens on October 2026 and shows **$358.74** spend and **$8,500.00** income.
