# To categorize: design

## Intent
A member clears their uncategorized transactions in a few clicks. One page, "To categorize", lists everything that needs a look, each row with a suggested category and the reason for it.

**Why this problem:** self-employed members have to categorize their own spending, and it usually waits until tax time. Uncategorized rows make the summary wrong and tax prep painful. Fixing this improves the data every other feature depends on, and it builds on recategorize instead of inventing data the vendor doesn't have.

## Goals, non-goals, anti-goals
**Goals**
- Every row that needs a look, in one list, with a count in the nav.
- A suggestion with a reason the member can judge ("You categorized Figma as software 2 times").
- Accept in one click, or pick something else.

**Non-goals**
- Training a model, background jobs that re-run suggestions, a settings screen, a `transportation` category.

**Anti-goals**
- A suggestion applied without the member clicking. Wrong money data is worse than missing data.
- Sending the LLM more than it needs.
- Defaulting to `other` when we have no idea.

## Depends on
`2026-12-17-sync-design.md`, `2026-12-17-monthly-summary-design.md` (for the badge) and `2026-12-17-recategorize-design.md` (for Accept).

## Constraints
| Constraint | Source | What we do |
|---|---|---|
| `category: null` means uncategorized | contract | Rows with `null` go on the list, debits and credits alike. |
| `direction` tells money in from money out | contract | A credit with no category is on the list, because it might be income or a refund. |

## Approaches
| Question | Options | Picked | Why |
|---|---|---|---|
| Apply suggestions? | Automatically, or only when the member accepts | **Member accepts** | A wrong category silently skews the summary and taxes. One click keeps the member in control. |
| Where suggestions come from | An LLM for every row, or cheap tiers first with the LLM last | **Tiers first** | The member's own history is the best signal, and a merchant table covers common cases. An LLM costs money, raises privacy questions and can make things up. |
| The LLM tier by default | On, or off | **Off** | It needs an API key and sends data to a third party. Turning it on is a deliberate choice (`SUGGEST_LLM_ENABLED=true`). |

## Design
**`GET /api/review?limit=&cursor=`:** one page of rows with a `null` category, newest first, each with a `suggestion` (or `null`). It pages like `GET /api/transactions`: default 50, max 100, with a `next_cursor`. `count` and `total_cents` (the sum of `amount_cents`) cover every uncategorized row, not just the page. Merchant history is built once per request, and Postgres does the counting, so we load one row per merchant and category instead of one per transaction.

**`GET /api/review/count`** returns just `{count, total_cents}` for the nav and summary badges. It skips suggestions and sync, so loading it on every page stays cheap and never calls the LLM.

**What's on the list:**
- `other` rows stay off, because `other` is a deliberate choice.
- Pending rows aren't added on their own. They already show a badge, and Accept couldn't clear them.

**Suggester** (`api/transactions/suggest/`): `suggest(txn)` returns `{category, source, reason}` or `None`. The first tier that answers wins. A suggestion the member couldn't save (`income` on a debit) is skipped, and the next tier gets a turn.

| Tier | How it works | Example reason |
|---|---|---|
| 1. History | Same normalized merchant: the member's most common category. Ties go to the most recent. | "You categorized Figma as software 3 times" |
| 2. Rules | A small merchant table in `rules.py` (Delta → travel, Figma → software). It matches the whole normalized name or its first words, so "delta" matches "Delta Air Lines" but not "Deltaville". | "Known merchant" |
| 3. LLM | Only when `SUGGEST_LLM_ENABLED=true`. It sees merchant, description, amount and direction, nothing else. An answer outside our list is thrown away, and any error means no suggestion. | "Suggested by AI" |

Merchant normalization: lowercase, strip punctuation and trailing legal suffixes like Inc and LLC, collapse spaces.

**LLM client** (`suggest/llm.py`): a `Classifier` interface, so tests use a fake with no network calls. The real client uses the `anthropic` SDK with `claude-opus-5-5` at low effort, a JSON schema whose `category` is an enum of our list, a server-side fallback model on refusal, and a 10s timeout with no retries. `ANTHROPIC_API_KEY` is passed through `docker-compose.yml`.

**UI** (`web/src/pages/Categorize.tsx` at `/categorize`), styled like a to-do list:
- The nav link is **To categorize** with a red count badge. It refreshes on every navigation and after any category save.
- The header shows a count pill and "N transactions to review · $X not in a category".
- Each row shows an unread dot, the merchant in bold, the date and description, the amount, and the suggestion's reason.
- **Accept** saves the suggestion in one click. A select with Update and Cancel picks something else. Both use the recategorize editor.
- **Load more** fetches the next page. Clearing every row on a page fetches the next one without a click.
- A row leaves the list once Ledgerly confirms. If the save fails, it stays with the "Update failed" message.
- Loading, error-with-retry, stale and "All sorted" states.
- The summary shows "N uncategorized, $X not in a category. Categorize them →", linking here. Its Uncategorized bar links here too.

**How we'd know it worked:**
- The share of spend, by dollars, that's categorized.
- The median time from a transaction appearing to it being categorized.
- The acceptance rate for each tier. A low rate means that tier's suggestions are wrong.
- Fewer uncategorized rows per member per week.

## Edge cases
| Case | Handling |
|---|---|
| Rows are categorized before Load more is clicked | The cursor is a place in the order, not a count, so no row is skipped. |
| Every loaded row is cleared but more remain | The next page loads. "All sorted" only shows when nothing is left. |
| No tier has an answer | The row still appears, with `suggestion: null`. |
| History tie | The most recently categorized option wins. |
| LLM returns an invalid category or times out | No suggestion. |
| LLM flag is off | The client is never called. |

## Known limits
- **With the LLM on, suggestions run inside the request, one row at a time**, each with a 10s timeout. A page of 50 could take minutes. The fix is computing suggestions in a background job and storing them per transaction.

## Done when
- `normalize("  Blue Bottle Coffee, Inc. ")` equals `normalize("BLUE BOTTLE COFFEE")`.
- With the seed data, `GET /api/review` includes `txn_000004` with `{category: "travel", source: "rule"}`. Accepting it removes it from the list, and the October summary then shows travel 31275 and uncategorized 0.
- After categorizing one Figma row, a new uncategorized Figma row dated today (created with a vendor `POST`, then a sync) gets `source: "history"` with a reason that mentions the count.
- With 7 uncategorized rows, `?limit=3` returns pages of 3, 3 and 1 with no overlap, each with `count: 7`. `?limit=0` and `?cursor=!!` return 400.
- Fake LLM tests: an invalid category returns `None`, a valid one returns `source: "llm"`, and with the flag off the client is never called.

Run: `docker compose exec api python manage.py test transactions.tests.test_suggest`
