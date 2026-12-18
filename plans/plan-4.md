# Plan 4: Our idea, a "To categorize" list with category suggestions

## Goal
A member clears their uncategorized transactions in a few clicks. One page, "To categorize", lists everything that needs a look, each row with a suggested category and the reason for it.

**Why this problem:** self-employed members have to categorize their own spending, and it usually waits until tax time. Uncategorized rows make the summary wrong and tax prep painful. Fixing this improves the data every other feature depends on, and it builds on plan 3 instead of inventing data the vendor doesn't have.

## Depends on
Plan 0, plan 2 (for the badge) and plan 3 (for the Accept action). Build the suggester first, on its own, with tests.

## Assumptions
| Assumption | Source | What we do |
|---|---|---|
| `category: null` means nobody has looked at the row yet | contract | These rows go on the "To categorize" list. |
| `other` is a deliberate choice | our choice | `other` rows stay off the list. |
| Wrong money data is worse than missing data | our choice | Suggestions are **never** applied automatically. The member clicks to accept. |
| A member's own history is the best signal | our choice | Check history first, then rules, then (optionally) an LLM. |
| An LLM costs money, raises privacy concerns, and can make things up | our choice | It's off by default, receives only minimal input, and its answer must come from our list. |

## Design

**List, `GET /api/review`:** every row with a `null` category, debits and credits alike, newest first. Pending rows aren't added on their own: they already show a badge, and keeping them here would mean Accept doesn't clear them. Each row has a `suggestion` (or `null`). The response also returns `count` and `total_cents` (the sum of `amount_cents`). There's no paging: the list is meant to stay short. Merchant history is built once per request, not per row.

**`GET /api/review/count`** returns just `{count, total_cents}` for the nav and summary badges. It skips suggestions, so loading it on every page never calls the LLM.

**Suggester** (the `api/transactions/suggest/` package): `suggest(txn)` returns `{category, source, reason}` or `None`. The first tier that answers wins.

| Tier | How it works | Example reason |
|---|---|---|
| 1. History | Same normalized merchant: the member's most common category. Ties go to the most recent. | "You categorized Figma as software 3 times" |
| 2. Rules | A small static merchant table in `rules.py` (Delta → travel, Figma → software, and so on). It matches the whole normalized name or its first words, so "delta" matches "Delta Air Lines" but not "Deltaville". No description keywords. | "Known merchant" |
| 3. LLM | Only when `SUGGEST_LLM_ENABLED=true` (the default is false). The input is merchant, description, amount and direction, nothing else. An answer outside our list is thrown away. Any error means no suggestion. | "Suggested by AI" |

Merchant normalization: lowercase, strip punctuation and trailing legal suffixes like Inc and LLC, collapse spaces.

**LLM client** (`suggest/llm.py`): a `Classifier` interface, so tests use a fake one with no network calls.
- The real client uses the `anthropic` SDK with `claude-opus-5-5` at low effort.
- Its output is constrained to a JSON schema whose `category` is an enum of our list.
- Refusals fall back to another model on the server (`fallbacks: "default"`).
- It has a 10s timeout and no retries, because it runs inside the `/api/review` request.
- `ANTHROPIC_API_KEY` is passed through `docker-compose.yml`.

**UI** (`web/src/pages/Categorize.tsx` at `/categorize`), styled like a to-do list:
- The nav link is **To categorize** with a red count badge. The badge refreshes on every navigation and after any category save, from any page.
- The header shows "To categorize" with a count pill and "N transactions to review · $X not in a category". Each row looks like a message: an unread dot, the merchant in bold, the date and description below, and the amount on the right.
- A list showing each suggestion's reason, an Accept button that saves the suggestion in one click, and a select with plan 3's Update and Cancel for picking a different category. Both use `CategoryEditor`.
- A row leaves the list once Ledgerly confirms. If the save fails, it stays with plan 3's "Update failed" message. The counter goes down as rows are cleared.
- Loading, error-with-retry, stale and "All sorted" states.
- The summary page shows a badge, "N uncategorized, $X not in a category. Categorize them →", that links here. Its Uncategorized bar links here too.

**How we'd know it worked:**
- The share of spend, by dollars, that's categorized.
- The median time from a transaction appearing to it being categorized.
- The acceptance rate for each tier.
- Fewer uncategorized rows per member per week.

## Edge cases
| Case | Handling |
|---|---|
| No tier has an answer | The row still appears, with `suggestion: null`. We never default to `other`. |
| History tie | The most recently categorized option wins. |
| LLM returns an invalid category or times out | No suggestion. |
| LLM flag is off | The client is never called. |

## Out of scope
Training a model, background jobs that re-run suggestions, a settings screen for member preferences, a `transportation` category.

## Done when
- `normalize("  Blue Bottle Coffee, Inc. ")` equals `normalize("BLUE BOTTLE COFFEE")`.
- With the seed data, `GET /api/review` includes `txn_000004` with `{category: "travel", source: "rule"}`. Accepting it removes it from the list, and the October summary then shows travel 31275 and uncategorized 0.
- After categorizing one Figma row, a new uncategorized Figma row (created with a vendor `POST`, then a sync) gets `source: "history"` with a reason that mentions the count.
- Fake LLM tests: an invalid category returns `None`, a valid one returns `source: "llm"`, and with the flag off the client is never called.

Run: `docker compose exec api python manage.py test transactions.tests.test_suggest`
