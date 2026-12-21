#!/usr/bin/env python3
"""Insert fake transactions into Ledgerly (the vendor), then ask our API to sync them.

Standard library only, so it runs on the host with plain `python3`.

    python3 scripts/generate_transactions.py --count 120
    python3 scripts/generate_transactions.py --count 30 --uncategorized 0.5 --seed 7

Ledgerly keeps rows in memory, so they disappear when the vendor container restarts.
"""

import argparse
import json
import random
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta

from sync_now import sync_now

# (merchant, category, description, min_cents, max_cents). Categories match api/transactions/categories.py.
DEBITS = [
    ("Blue Bottle Coffee", "meals", "Coffee", 450, 2500),
    ("Sweetgreen", "meals", "Lunch", 1200, 4500),
    ("Chipotle", "meals", "Team lunch", 1500, 12000),
    ("GitHub", "software", "Team plan", 400, 2100),
    ("Figma", "software", "Professional seat", 1500, 4500),
    ("AWS", "software", "Monthly usage", 2000, 60000),
    ("Notion", "software", "Plus plan", 1000, 2000),
    ("Delta Air Lines", "travel", "Flight", 15000, 90000),
    ("Uber", "travel", "Ride", 1200, 6500),
    ("Marriott", "travel", "Hotel", 18000, 70000),
    ("Staples", "office", "Supplies", 800, 15000),
    ("WeWork", "office", "Desk rental", 25000, 60000),
    ("IRS", "taxes", "Estimated tax payment", 100000, 500000),
    ("Amazon", "other", "Order", 900, 25000),
]
CREDITS = [
    ("Acme Studio LLC", "income", "Invoice payment", 150000, 1200000),
    ("Globex Corp", "income", "Retainer", 200000, 800000),
    ("Stripe", "income", "Payout", 20000, 300000),
]
ACCOUNTS = ["acc_checking", "acc_card"]


def request(method: str, url: str, body: dict | None = None) -> dict | None:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


def make_row(rng: random.Random, start: date, days: int, uncategorized: float) -> dict:
    is_credit = rng.random() < 0.15
    merchant, category, description, lo, hi = rng.choice(CREDITS if is_credit else DEBITS)
    row = {
        "account_id": "acc_checking" if is_credit else rng.choice(ACCOUNTS),
        "posted_on": (start + timedelta(days=rng.randrange(days))).isoformat(),
        "amount_cents": rng.randint(lo, hi),
        "direction": "credit" if is_credit else "debit",
        "merchant": merchant,
        "description": description,
    }
    # Leave some debits uncategorized so the "To categorize" page has work. Income always has a category.
    if is_credit or rng.random() >= uncategorized:
        row["category"] = category
    return row


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--count", type=int, default=120, help="rows to insert (default 120, enough for 3 pages of 50)")
    p.add_argument("--days", type=int, default=90, help="spread posted_on over the last N days (default 90)")
    p.add_argument("--uncategorized", type=float, default=0.2, help="share of debits with no category (default 0.2)")
    p.add_argument("--seed", type=int, default=None, help="random seed for repeatable data")
    p.add_argument("--vendor", default="http://localhost:8080", help="Ledgerly base URL")
    p.add_argument("--api", default="http://localhost:8000", help="our API base URL; empty to skip the sync")
    args = p.parse_args()

    if args.count < 1 or args.days < 1 or not 0 <= args.uncategorized <= 1:
        p.error("--count and --days must be >= 1, --uncategorized must be between 0 and 1")

    rng = random.Random(args.seed)
    start = date.today() - timedelta(days=args.days - 1)

    try:
        request("GET", f"{args.vendor}/health")
    except (urllib.error.URLError, OSError) as e:
        print(f"Ledgerly is not reachable at {args.vendor}: {e}. Is `just up` running?", file=sys.stderr)
        return 1

    created = []
    for i in range(args.count):
        try:
            created.append(request("POST", f"{args.vendor}/v1/transactions", make_row(rng, start, args.days, args.uncategorized)))
        except urllib.error.HTTPError as e:
            print(f"insert {i + 1} failed: {e.code} {e.read().decode()}", file=sys.stderr)
            return 1
    print(f"Inserted {len(created)} transactions into Ledgerly ({created[0]['id']} .. {created[-1]['id']}).")

    if args.api:
        try:
            print(f"Synced: {sync_now(args.api, full=True)}")  # the rows are backdated, so a recent crawl would miss them
        except (urllib.error.URLError, OSError) as e:
            print(f"Sync call failed ({e}). The next page load asks for a sync.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
