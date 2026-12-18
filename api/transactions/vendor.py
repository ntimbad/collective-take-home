"""The only module that talks to Ledgerly."""

import json
import urllib.error
import urllib.request

from django.conf import settings

TIMEOUT = 5
PAGE_SIZE = 100


class VendorError(Exception):
    def __init__(self, status: int | None, code: str, message: str):
        super().__init__(message)
        self.status = status  # HTTP status from the vendor, None if unreachable
        self.code = code
        self.message = message

    @property
    def not_found(self) -> bool:
        return self.status == 404


def _request(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{settings.VENDOR_URL}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read())["error"]
            raise VendorError(e.code, err.get("code", "vendor_error"), err.get("message", "")) from e
        except (ValueError, KeyError, TypeError):
            raise VendorError(e.code, "vendor_error", f"Vendor returned {e.code}.") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise VendorError(None, "vendor_unavailable", f"Vendor unreachable: {e}") from e


def list_all() -> list[dict]:
    """Crawl every page. Raises VendorError if any page fails (never returns a partial list)."""
    rows, cursor = [], None
    while True:
        path = f"/v1/transactions?limit={PAGE_SIZE}"
        if cursor:
            path += f"&cursor={cursor}"
        page = _request("GET", path)
        rows.extend(page["data"])
        cursor = page.get("next_cursor")
        if not cursor:
            return rows


def health() -> str:
    return _request("GET", "/health")["status"]


def get(txn_id: str) -> dict:
    return _request("GET", f"/v1/transactions/{txn_id}")


def update(txn_id: str, fields: dict) -> dict:
    return _request("PUT", f"/v1/transactions/{txn_id}", fields)
