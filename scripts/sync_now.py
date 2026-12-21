#!/usr/bin/env python3
"""Ask our API for a sync and wait for the worker to finish it. Standard library only.

    python3 scripts/sync_now.py
"""

import argparse
import json
import sys
import time
import urllib.request


def _call(method: str, url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=30) as resp:
        return json.loads(resp.read())


def sync_now(api: str, timeout: float = 60, full: bool = False) -> dict:
    """The finished job, or the unfinished one after `timeout` seconds."""
    job = _call("POST", f"{api}/api/sync" + ("?mode=full" if full else ""))
    deadline = time.monotonic() + timeout
    while job["state"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.5)
        job = _call("GET", f"{api}/api/sync/jobs/{job['id']}")
    return job


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--full", action="store_true", help="crawl everything, not just the last 2 days")
    args = parser.parse_args()
    job = sync_now(args.api, full=args.full)
    print(json.dumps(job, indent=2))
    sys.exit(0 if job["state"] == "succeeded" else 1)
