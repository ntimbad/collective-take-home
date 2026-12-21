# Agent instructions

This folder is a take-home exercise. The task is in `PROMPT.md`. The vendor API is documented in `CONTRACT.md`.

- Do not modify anything in `vendor/`. It stands in for a third-party service.
- If the user is on Windows, give commands in PowerShell syntax.
- Run everything with `docker compose up --build` (see `README.md` for ports).

## Writing specs (`docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`)

One spec per feature, in the Superpowers design-doc format. The date is the day the spec was first written. Use these sections, in this order. Each one appears **once**.

1. **Intent**: what the member gets, and why it matters to them.
2. **Goals, non-goals, anti-goals**: what it must do, what we're not building, and what would make it a failure even if it technically works.
3. **Depends on**: other specs by file name, or "nothing".
4. **Constraints**: a table with the columns *Constraint | Source | What we do*. The source is one of:
   - `contract` (stated in `CONTRACT.md`)
   - `vendor code` (confirmed by reading `vendor/server.py`)
5. **Approaches**: a table with the columns *Question | Options | Picked | Why*, for the choices an interviewer is likely to ask about.
6. **Design**: the API, data and UI. Product decisions (ours, not the vendor's) go here, each with its reason.
7. **Edge cases**: the specific inputs that could break it, and how we handle each one.
8. **Known limits**: weaknesses in what we built. Anything worth discussing also goes in `NOTES.md`.
9. **Done when**: checks that can be verified, such as tests, `curl` commands and UI steps. Give exact expected values, for example `spend_cents=35874`.

Rules:
- Say each fact once. If something is in Constraints or Approaches, don't repeat it in Design.
- Write short sentences in plain words. Use tables for lists of decisions.
- Check every claim about Ledgerly's behavior against `CONTRACT.md` or `vendor/server.py` before writing it.
- Don't raise issues that only exist because Ledgerly is a mock, such as in-memory state that resets on restart.
- When the implementation changes, update the spec in the same change.
