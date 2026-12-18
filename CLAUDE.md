# Agent instructions

This folder is a take-home exercise. The task is in `PROMPT.md`. The vendor API is documented in `CONTRACT.md`.

- Do not modify anything in `vendor/`. It stands in for a third-party service.
- If the user is on Windows, give commands in PowerShell syntax.
- Run everything with `docker compose up --build` (see `README.md` for ports).

## Writing plans (`plans/plan-N.md`)

Use these sections, in this order. Each one appears **once**.

1. **Goal**: one or two sentences on what the member gets. No separate "goals for the AI" block.
2. **Depends on**: earlier plans this needs, or "nothing".
3. **Assumptions**: a table with the columns *Assumption | Source | What we do*. The source is one of:
   - `contract` (stated in `CONTRACT.md`)
   - `vendor code` (confirmed by reading `vendor/server.py`)
   - `our choice` (a product decision, so say why)
4. **Design**: the API, data and UI. State each decision once, with its reason. Name a rejected alternative only if an interviewer is likely to ask about it.
5. **Edge cases**: the specific inputs that could break it, and how we handle each one.
6. **Out of scope / known limits**: what we're not building. Anything worth discussing also goes in `NOTES.md`.
7. **Done when**: checks that can be verified, such as tests, `curl` commands and UI steps. Give exact expected values, for example `spend_cents=35874`.

Rules:
- Say each fact once. If something is in the Assumptions table, don't repeat it in Design.
- Write short sentences in plain words. Use tables for lists of decisions.
- Check every claim about Ledgerly's behavior against `CONTRACT.md` or `vendor/server.py` before writing it.
- Don't raise issues that only exist because Ledgerly is a mock, such as in-memory state that resets on restart.
- When the implementation changes, update the plan in the same change.
