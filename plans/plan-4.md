# Plan 4: Our idea, a review inbox with category suggestions

## Goal
A member clears their uncategorized transactions in a few clicks. One inbox lists everything that needs a look, each row with a suggested category and the reason for it.

**Why this problem:** self-employed members have to categorize their own spending, and it usually waits until tax time. Uncategorized rows make the summary wrong and tax prep painful. Fixing this improves the data every other feature depends on, and it builds on plan 3 instead of inventing data the vendor doesn't have.

## Depends on
Plan 0, plan 2 (for the badge) and plan 3 (for the Accept action). Build the suggester first, on its own, with tests.

## Assumptions
| Assumption | Source | What we do |
|---|---|---|
| `category: null` means nobody has looked at the row yet | contract | These rows go into the inbox. |
| `other` is a deliberate choice | our choice | `other` rows stay out of the inbox. |
| Wrong money data is worse than missing data | our choice | Suggestions are **never** applied automatically. The member clicks to accept. |
| A member's own history is the best signal | our choice | Check history first, then rules, then (optionally) an LLM. |
| An LLM costs money, raises privacy concerns, and can make things up | our choice | It's off by default, receives only minimal input, and its answer must come from our list. |

## Design

**Inbox, `GET /api/review`:** includes rows with a `null` category, pending rows, and credits with a `null` category. Each row has a `suggestion` (or `null`). The response also returns `count` and `total_cents`.

**Suggester** (the `api/transactions/suggest/` package): `suggest(txn)` returns `{category, source, reason}` or `None`. The first tier that answers wins.

| Tier | How it works | Example reason |
|---|---|---|
| 1. History | Same normalized merchant: the member's most common category. Ties go to the most recent. | "You categorized Figma as software 3 times" |
| 2. Rules | A small static merchant table (Delta → travel, Figma → software, and so on). Description keywords are a weaker signal and don't count on their own. | "Known merchant" |
| 3. LLM | Only when `SUGGEST_LLM_ENABLED=true` (the default is false). The input is merchant, description, amount and direction, nothing else. An answer outside our list is thrown away. Any error means no suggestion. | "Suggested by AI" |

Merchant normalization: lowercase, strip punctuation and legal suffixes like Inc and LLC, collapse spaces. The LLM sits behind a small client interface that can be swapped out, and tests use a fake one with no network calls. If we use it, look up the model ID rather than guessing it.

**UI** (`web/src/pages/Review.tsx`): a list showing each suggestion's reason, an Accept button that calls plan 3's `PATCH`, and a select for choosing a different category. The counter goes down as rows are cleared. The summary page shows a badge: "N uncategorized, $X not in a category".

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
- With the seed data, `GET /api/review` includes `txn_000004` with `{category: "travel", source: "rule"}`. Accepting it removes it from the inbox, and the October summary then shows travel 31275 and uncategorized 0.
- After categorizing one Figma row, a new uncategorized Figma row (created with a vendor `POST`, then a sync) gets `source: "history"` with a reason that mentions the count.
- Fake LLM tests: an invalid category returns `None`, a valid one returns `source: "llm"`, and with the flag off the client is never called.

Run: `docker compose exec api python manage.py test transactions.tests.test_suggest`
