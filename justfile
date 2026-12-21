# Ledger task runner. Run `just` to list recipes.

api := "http://localhost:8000"
vendor := "http://localhost:8080"

default:
    @just --list

# Build all Docker images (vendor, api, web)
build:
    docker compose build

# Build and run the whole stack in the foreground (Ctrl-C to stop)
run:
    docker compose up --build

# Build and run the stack in the background, then wait until the API answers
up:
    docker compose up --build -d
    @echo "Waiting for the API..."
    @until curl -sf {{api}}/api/ping > /dev/null; do sleep 1; done
    @echo "web    http://localhost:5173"
    @echo "api    {{api}}/api/ping"
    @echo "vendor {{vendor}}/v1/transactions"

# Stop the stack (keeps the Postgres volume)
down:
    docker compose down

# Stop the stack and delete the Postgres volume
reset:
    docker compose down -v

# Follow logs, optionally for one service: `just logs api`
logs service="":
    docker compose logs -f {{service}}

# Run the Django unit tests in a throwaway api container. Pass a label to narrow: `just test transactions.tests.test_list`
test target="transactions":
    docker compose run --rm api python manage.py test {{target}}

# Type-check the web app
typecheck:
    docker compose run --rm --no-deps web npx tsc -b

# Run unit tests and the web type-check
check: test typecheck

# Insert fake transactions into Ledgerly and sync them: `just seed 120`. Extra flags go to the script.
seed count="120" *flags:
    python3 scripts/generate_transactions.py --count {{count}} --vendor {{vendor}} --api {{api}} {{flags}}

# Sync Ledgerly into Postgres now: the last 2 days, or everything with `just sync --full`
sync *flags:
    python3 scripts/sync_now.py --api {{api}} {{flags}}

# Show the API's paging: first page of `limit` rows, then the page after it
pages limit="50":
    #!/usr/bin/env bash
    set -euo pipefail
    summary='import json,sys; d=json.load(sys.stdin); r=d["results"]; print("%s: %d rows, %s .. %s, next_cursor=%s" % (sys.argv[1], len(r), r[0]["posted_on"], r[-1]["posted_on"], d["next_cursor"]))'
    first=$(curl -sf "{{api}}/api/transactions?limit={{limit}}")
    echo "$first" | python3 -c "$summary" "page 1"
    cursor=$(echo "$first" | python3 -c 'import json,sys; print(json.load(sys.stdin)["next_cursor"] or "")')
    if [ -n "$cursor" ]; then
      curl -sf "{{api}}/api/transactions?limit={{limit}}&cursor=$cursor" | python3 -c "$summary" "page 2"
    else
      echo "Only one page. Run 'just seed' to add more rows."
    fi

# Open a Django shell in the running api container
shell:
    docker compose exec api python manage.py shell
