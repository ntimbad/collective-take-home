# Plan 4: Our idea (requirement 4): Review inbox with tiered category suggester

## Goals (for the implementing AI)
**Depends on:** plan-0, plan-2 (badge), plan-3 (accept action). Build the suggester module first, in isolation, with tests.

**Deliver (in this order):**
1. `api/transactions/suggest/` package: `normalize.py` (merchant normalization), `history.py` (tier 1), `rules.py` (tier 2, static table), `llm.py` (tier 3, flag-gated, injectable client), `__init__.py` with `suggest(txn) -> Suggestion | None` where `Suggestion = {category, source: "history"|"rule"|"llm", reason: str}`.
2. `GET /api/review`: rows needing review (`category IS NULL`, plus pending rows, plus null-category credits), each with `suggestion`; response also has `count` and `total_cents`.
3. React `web/src/pages/Review.tsx`: list with reason text, Accept button (calls plan-3 PATCH), category override select, shrinking counter; summary page badge linking here.

**Decisions already made (do not revisit):**
- Suggestions are never auto-applied; one click by the member.
- First tier that answers wins: history, then rules, then LLM.
- LLM tier: environment flag `SUGGEST_LLM_ENABLED` default false; input limited to merchant, description, amount, direction; output must be one of the fixed categories else discarded; any error/timeout -> no suggestion. Tests use a fake client; no network in tests.
- `other` is a real category, not "uncategorized".
- Delta maps to `travel`.

**Acceptance:**
- `normalize("  Blue Bottle Coffee, Inc. ")` and `normalize("BLUE BOTTLE COFFEE")` produce the same key.
- Seed: `GET /api/review` includes txn_000004 with `suggestion = {category: "travel", source: "rule"}`. Accepting it via the UI moves it out of the inbox; October summary then shows travel 31275 and uncategorized 0.
- History: after categorizing one Figma row, a new uncategorized "Figma" row (create via vendor POST, then sync) gets `source: "history"`, reason mentions the count.
- History tie -> most recently categorized wins. Rows with no match from tiers 1-2 and LLM disabled -> `suggestion: null` (the row still appears, just without a suggestion).
- With a fake LLM client returning an invalid category -> `None`; returning a valid one -> `source: "llm"`; with the flag off the client is never called.
- Suggester never reads rows from other accounts' members (single member now; keep the query scoped by a member filter hook for later).

**Constraints:** no new heavy dependencies; LLM client behind a small interface; if used, the model ID must be looked up, not guessed (see claude-api skill).

**Out of scope:** learning/ML training, background re-suggestion jobs, member-level preferences UI.

**Verify with:** `docker compose exec api python manage.py test transactions.tests.test_suggest`; walk the Delta flow in the browser.


## Decisions (explicit, do not revisit without a reason)
| # | Decision | Why | Rejected alternative |
|---|----------|-----|----------------------|
| 4.1 | Idea = review inbox + suggester for uncategorized rows | Fixes the data every other feature depends on; fits the time box | Tax estimator; cash-flow forecast |
| 4.2 | Suggestions are never auto-applied; one click to accept | Money data: the member stays in control | Auto-categorize |
| 4.3 | Tier order is strict: history, then rules, then LLM; first answer wins | Cheapest and most trustworthy first | Blend scores |
| 4.4 | Tier 1 history: normalized merchant, most common category, ties -> most recent | Reflects the member's own habits | Global popularity |
| 4.5 | Normalization = lowercase, strip punctuation and legal suffixes, collapse spaces | "Blue Bottle Coffee, Inc." matches "BLUE BOTTLE COFFEE" | Exact string match |
| 4.6 | Tier 2: small static merchant table plus weaker description keywords; a keyword alone is not enough | Predictable and explainable | Large rules engine |
| 4.7 | Tier 3 LLM off by default (`SUGGEST_LLM_ENABLED=false`), input limited to merchant, description, amount, direction; output must be in the fixed list; any error -> no suggestion | Privacy and cost; can't hallucinate a category | LLM on by default; free-text output |
| 4.8 | LLM behind a small injectable client; tests use a fake, no network | Deterministic tests | Real calls in tests |
| 4.9 | Inbox contains null-category rows, pending rows, and null-category credits | Anything the member should look at. Pending rows are my addition; drop them if too noisy | Only uncategorized debits |
| 4.10 | No suggestion is fine: row still appears with `suggestion: null` | Honest over wrong | Always guess `other` |
| 4.11 | Keep `travel` only; do not add `transportation` | Fixed list stays small; Delta -> travel | Add a rideshare/parking category |
| 4.12 | Success is measured by % spend categorized, time to categorize, acceptance rate by tier | Ties back to NOTES.md "how to measure" | Vanity metrics |

## Problem
Self-employed members must categorize their own spending; nothing is done for them until tax time. Uncategorized rows make the summary wrong and tax prep painful. Today the only way to fix that is hunting through the list.

## Why this one
- It directly improves the data every other feature depends on.
- Achievable in the time box and easy to defend.
- It uses the recategorize flow (plan 3) rather than inventing new data the vendor does not have.

## What we build
- **Needs review** view: uncategorized rows (`category IS NULL`) plus pending rows, newest first, with count and total dollars.
- Each row shows a suggested category with the reason, and an Accept button. The member can pick a different category instead.
- Accepting calls the plan 3 PATCH. The row leaves the inbox, count shrinks.
- Badge on the summary: "N uncategorized, $X not in a category".
- Nothing is ever auto-applied. Suggestions only.

## Tiered suggester
`GET /api/transactions/<id>/suggestion` or included inline as `suggestion: {category, source, confidence}` on inbox rows.

**Tier 1: member history.** Same normalized merchant already categorized by this member -> suggest the most common category (ties -> most recent). Source: "You categorized <merchant> as <category> N times".
- Normalize merchant: lowercase, strip punctuation, collapse spaces.

**Tier 2: merchant/keyword rules.** Small static table (Delta, United, Uber, Figma, Adobe, ...) -> category. Source: "Known merchant".
- Add description keywords as weaker signal ("AUS to SFO" alone is not enough).

**Tier 3 (optional, behind a flag, default off): LLM.** Only for rows tiers 1-2 cannot place.
- Input: merchant, description, amount, direction only. No account ids, no other rows.
- Output: must be one of our fixed categories (constrained / validated); anything else is discarded.
- Failures and timeouts just mean no suggestion.
- Privacy and accuracy tradeoffs documented in NOTES.md.

Order is strict: first tier that answers wins. Suggestion always carries its source.

## Category naming
Use `travel` for flights/hotels. Decide later whether to add `transportation` (rideshare, parking). The suggester maps Delta -> travel.

## Success metrics (for NOTES.md)
- % of spend (by dollars) that is categorized.
- Median time from transaction appearing to categorized.
- Suggestion acceptance rate by tier.
- Reduction in uncategorized count per member per week.

## Done when
- Seed: Delta (txn_000004) appears in inbox with suggestion `travel` (tier 2); accepting moves it out and the October summary shows travel 31275.
- Figma history suggestion works if a new Figma row is created.
- Tests: normalization, tier order, history tie-break, no suggestion case, LLM output validation (with a fake client).
