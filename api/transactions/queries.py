"""Query building for the transactions list, kept separate from the view so it can be tested directly."""

import base64
from datetime import date

from django.db.models import Q

from . import categories
from .models import Transaction

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
UNCATEGORIZED = "uncategorized"


class BadRequest(Exception):
    pass


def _date(name: str, value: str) -> date:
    try:
        if len(value) != 10:
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        raise BadRequest(f"{name} must be YYYY-MM-DD.")


def encode_cursor(txn: Transaction) -> str:
    return base64.urlsafe_b64encode(f"{txn.posted_on.isoformat()}|{txn.id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[date, str]:
    try:
        posted, txn_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
        return date.fromisoformat(posted), txn_id
    except (ValueError, UnicodeError):
        raise BadRequest("cursor is invalid.")


def parse_limit(value) -> int:
    if value is None:
        return DEFAULT_LIMIT
    try:
        limit = int(value)
    except ValueError:
        raise BadRequest("limit must be an integer.")
    if not 1 <= limit <= MAX_LIMIT:
        raise BadRequest(f"limit must be between 1 and {MAX_LIMIT}.")
    return limit


def filter_transactions(params: dict):
    """Apply category/from/to/status/cursor to a queryset ordered posted_on desc, id desc.
    Raises BadRequest on invalid input."""
    qs = Transaction.objects.all()

    category = params.get("category")
    if category:
        if category == UNCATEGORIZED:
            qs = qs.filter(category__isnull=True)
        elif categories.is_valid(category):
            qs = qs.filter(category=category)
        else:
            raise BadRequest(f"Unknown category '{category}'.")

    start = _date("from", params["from"]) if params.get("from") else None
    end = _date("to", params["to"]) if params.get("to") else None
    if start and end and start > end:
        raise BadRequest("from must not be after to.")
    if start:
        qs = qs.filter(posted_on__gte=start)
    if end:
        qs = qs.filter(posted_on__lte=end)

    status = params.get("status")
    if status:
        if status not in ("pending", "posted"):
            raise BadRequest("status must be pending or posted.")
        qs = qs.filter(status=status)

    qs = qs.order_by("-posted_on", "-id")

    if params.get("cursor"):
        posted, txn_id = decode_cursor(params["cursor"])
        # The first condition is redundant, but Postgres can't start an index scan from an OR. With it, a deep
        # page starts at the cursor's day instead of walking down from the newest row.
        qs = qs.filter(posted_on__lte=posted).filter(Q(posted_on__lt=posted) | Q(posted_on=posted, id__lt=txn_id))
    return qs


def serialize(txn: Transaction) -> dict:
    signed = -txn.amount_cents if txn.direction == "debit" else txn.amount_cents
    return {
        "id": txn.id,
        "account_id": txn.account_id,
        "posted_on": txn.posted_on.isoformat(),
        "amount_cents": txn.amount_cents,
        "signed_amount_cents": signed,
        "direction": txn.direction,
        "currency": txn.currency,
        "merchant": txn.merchant,
        "category": txn.category,
        "description": txn.description,
        "status": txn.status,
        "updated_at": txn.updated_at,
    }


def page(params: dict) -> tuple[list[Transaction], str | None]:
    limit = parse_limit(params.get("limit"))
    qs = filter_transactions(params)
    rows = list(qs[: limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    return rows, (encode_cursor(rows[-1]) if has_more else None)
