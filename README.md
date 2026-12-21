# Ledger

Start with `PROMPT.md`, then `CONTRACT.md`.

```
docker compose up --build
```

| Service | URL | What |
|---|---|---|
| web | http://localhost:5173 | React + TypeScript (Vite) |
| api | http://localhost:8000/api/ping | Django + DRF |
| worker | (no port) | Runs the syncs with Ledgerly, and a full crawl nightly at 08:00 UTC (`docker compose logs -f worker`) |
| vendor | http://localhost:8080/v1/transactions | Ledgerly (do not edit) |
| db | localhost:5433 | Postgres 16, user/password/db `ledger` |

On Windows, ask your AI assistant to adapt any command for PowerShell.

Run Django commands: `docker compose exec api python manage.py <command>`.

## Shortcuts (`just`)

With [just](https://github.com/casey/just) installed, run `just` to list the recipes. The main ones:

| Recipe | What |
|---|---|
| `just run` / `just up` | Build and start the stack (foreground / background) |
| `just test` | Django unit tests (`just test transactions.tests.test_list` to narrow) |
| `just check` | Unit tests plus the web type-check |
| `just seed 120` | Insert 120 fake transactions into Ledgerly and sync them (`scripts/generate_transactions.py`) |
| `just sync` | Sync the last 2 days now and print the finished job. `just sync --full` crawls everything. |
| `just pages` | Fetch the first two pages of `/api/transactions` to show the cursor paging |
| `just down` / `just reset` | Stop the stack / stop it and delete the Postgres volume |

The worker doesn't reload when code changes: run `docker compose restart worker`.

Seeded rows live only in Ledgerly's memory, so they go away when the vendor container restarts.
