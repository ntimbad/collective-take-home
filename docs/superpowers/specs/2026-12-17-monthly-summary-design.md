# Monthly summary: design

## Intent
For a chosen month, a member sees what they spent, what they earned, and where the money went by category. For a self-employed member these numbers feed taxes, so every number has to be explainable.

## Goals, non-goals, anti-goals
**Goals**
- Spend, income and net for any month, plus spend by category.
- The numbers add up, and the member can click into the rows behind each one.
- Say which numbers may still change (pending rows).

**Non-goals**
- Currency conversion, a year view, a charting library.

**Anti-goals**
- A refund counted as income, which overstates earnings.
- Guessing that money in with no category is income.
- Hiding a negative category total so the page looks tidier.

## Depends on
`2026-12-17-sync-design.md`. `2026-12-17-transactions-page-design.md` for the links into filtered rows. The uncategorized badge links to `2026-12-18-to-categorize-design.md`.

## Constraints
| Constraint | Source | What we do |
|---|---|---|
| A credit is income **or** a refund | contract | Only credits with category `income` count as income. |
| Pending rows may still change | contract | Include them in totals, and report how much of each total is pending. |
| `posted_on` is the member's local date | contract | A month is `[first day, first day of next month)` on `posted_on`. |
| The seed is from October 2026, but today is December | vendor code | The UI opens on the latest month with data, not the current month. |

## Approaches
| Question | Options | Picked | Why |
|---|---|---|---|
| Refunds | Count as income, or subtract from their spend category | **Subtract** | A refund reverses a purchase. Counting it as income overstates earnings, and the member pays tax on income. |
| A credit with no category | Treat as income, or keep it out of both totals and send it to review | **Review** | It could be income or a refund. We don't guess with money. |
| Pending rows | Leave out, or include and flag | **Include and flag** | Leaving them out understates spend. Flagging says which number may change. |
| Where the math runs | Python over every row, or SQL `GROUP BY` | **SQL** | The database sums in one pass, and the view holds no logic. |

## Design
**Rules:**
- Income = credits in `income`.
- Spend = debits minus refunds (credits in any category other than `income`).
- Net = income minus spend.
- Uncategorized debits are real spend, with their own bucket.
- A debit already marked `income` at Ledgerly is counted as spend in an "income" bar. The recategorize spec blocks creating one.
- Integer cents everywhere, and only USD rows are summed.
- A category total can be negative when a refund is bigger than that month's spend. We show it, so the totals still add up.

**`GET /api/summary?month=YYYY-MM`:** the logic is `summarize(month)` in `summary.py`.

```
{month, spend_cents, income_cents, net_cents, pending_spend_cents, pending_income_cents, uncategorized_cents,
 unclassified_credit_cents, by_category: [{category, spend_cents}], last_synced_at, stale}
```
- A missing or malformed `month` returns 400. A month with no data returns 200 with zeros.
- `by_category` is sorted by spend, largest first. Uncategorized is `category: null`.
- Categories with activity are listed even when they net to 0 (software after the Figma refund), because it shows the refund fully offset the spend.

**`GET /api/summary/months`** returns the months that have data, for the picker.

**UI** (`web/src/pages/Summary.tsx` at `/summary`):
- A month picker that defaults to the latest month with data. The month lives in the URL (`?month=`).
- Three headline numbers: Spend, Income and Net. A pending note sits inside the tile it affects ("incl. $312.75 pending" under Spend), and Net says it may change while anything is pending.
- A banner when money in has no category.
- Category bars. Clicking one opens the transactions page filtered to that category and month. Uncategorized opens the "To categorize" page.
- Empty-month, loading, error-with-retry and stale states.

## Edge cases
| Case | Handling |
|---|---|
| Rows on the first and last day of the month | Included. Rows dated `09-30` and `11-01` are excluded. |
| A refund bigger than the month's spend | A negative category total, shown as-is. |
| A credit with a `null` category | Goes into `unclassified_credit_cents`, not income. |
| `month=2026-13`, `abc`, or missing | 400. |

## Known limits
- **It isn't clear whether `posted_on` is the purchase date or the settlement date.** The contract only says "the member's local date". A purchase on Oct 31 that settles Nov 2 could land in either month, and a pending row's date may move when it posts.

## Done when
- `GET /api/summary?month=2026-10` returns `spend_cents=35874`, `income_cents=850000`, `net_cents=814126`, `pending_spend_cents=31275`, `pending_income_cents=0`, `uncategorized_cents=31275`, and `by_category` with meals 4599, software 0 and uncategorized 31275.
  - Spend check: 4599 + 2400 + 31275 − 2400 = 35874.
- `month=2026-11` returns 200 with all zeros and an empty `by_category`.
- Tests pass for refund netting, the null-category credit, month boundaries, an empty month, pending reported, and a bad month.
- The UI opens on October 2026 and shows **$358.74** spend and **$8,500.00** income.
