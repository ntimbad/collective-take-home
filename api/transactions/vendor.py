"""The only module that talks to Ledgerly."""

import http.client
import json
import random
from collections.abc import Callable
from datetime import date
from time import sleep
from urllib.parse import quote, urlsplit

from django.conf import settings

TIMEOUT = 5
PAGE_SIZE = 100
PAGE_RETRIES = 3


class VendorError(Exception):
    def __init__(self, status: int | None, code: str, message: str):
        super().__init__(message)
        self.status = status  # HTTP status from the vendor, None if unreachable
        self.code = code
        self.message = message

    @property
    def not_found(self) -> bool:
        return self.status == 404


def _connect() -> http.client.HTTPConnection:
    url = urlsplit(settings.VENDOR_URL)
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    return cls(url.hostname, url.port, timeout=TIMEOUT)


def _request(method: str, path: str, body: dict | None = None, conn: http.client.HTTPConnection | None = None):
    """One vendor call. Pass `conn` to reuse a connection (keep-alive); otherwise one is opened and closed.
    If the server closes the connection, http.client reopens it on the next request."""
    own = conn is None
    conn = conn or _connect()
    data = json.dumps(body).encode() if body is not None else None
    try:
        conn.request(method, path, body=data, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read()
    except (OSError, http.client.HTTPException) as e:  # refused, DNS, timeout, dropped connection
        conn.close()
        raise VendorError(None, "vendor_unavailable", f"Vendor unreachable: {e}") from e
    finally:
        if own:
            conn.close()
    if resp.status >= 400:
        try:
            err = json.loads(raw)["error"]
            code, message = err.get("code", "vendor_error"), err.get("message", "")
        except (ValueError, KeyError, TypeError, AttributeError):
            code, message = "vendor_error", f"Vendor returned {resp.status}."
        raise VendorError(resp.status, code, message)
    try:
        return json.loads(raw or b"null")
    except ValueError as e:
        raise VendorError(None, "vendor_unavailable", f"Vendor sent invalid JSON: {e}") from e


def _get_page(path: str, conn: http.client.HTTPConnection) -> dict:
    """Retry a page that might work next time (no answer, 429, 5xx). The random wait stops many workers
    from retrying in step. Only for the crawl: `get` and `update` may have a member waiting."""
    for attempt in range(PAGE_RETRIES + 1):
        try:
            return _request("GET", path, conn=conn)
        except VendorError as e:
            temporary = e.status is None or e.status == 429 or e.status >= 500
            if not temporary or attempt == PAGE_RETRIES:
                raise
            sleep(random.uniform(0, 0.5 * 2**attempt))


def list_all(on_page: Callable[[int], None] | None = None, stop_before: date | None = None) -> list[dict]:
    """Crawl every page over one connection. Raises VendorError if any page fails (never returns a partial list).
    Calls `on_page` with the number of pages fetched so far. With `stop_before`, stop after the page that reaches
    rows posted before that date: the list is newest first, so everything after it is older."""
    rows, cursor, pages = [], None, 0
    conn = _connect()
    try:
        while True:
            path = f"/v1/transactions?limit={PAGE_SIZE}"
            if cursor:
                path += f"&cursor={quote(cursor, safe='')}"
            page = _get_page(path, conn)
            rows.extend(page["data"])
            pages += 1
            if on_page:
                on_page(pages)
            cursor = page.get("next_cursor")
            if not cursor or (stop_before and _reaches(page["data"], stop_before)):
                return rows
    finally:
        conn.close()


def _reaches(page: list, stop_before: date) -> bool:
    """Whether the page's last row is older than `stop_before`. A row we can't read says nothing, so keep going."""
    try:
        return date.fromisoformat(page[-1]["posted_on"]) < stop_before
    except (IndexError, KeyError, TypeError, ValueError):
        return False


def health() -> str:
    return _request("GET", "/health")["status"]


def get(txn_id: str) -> dict:
    return _request("GET", f"/v1/transactions/{txn_id}")


def update(txn_id: str, fields: dict) -> dict:
    return _request("PUT", f"/v1/transactions/{txn_id}", fields)
