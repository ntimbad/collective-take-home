"""Monthly summary. Income = `income` credits. Spend = debits minus refunds (credits in other categories).
A credit with no category is ambiguous, so it's reported on its own and counted as neither."""

import re
from datetime import date

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce, TruncMonth

from .models import Transaction
from .queries import BadRequest

INCOME = "income"


def parse_month(value) -> date:
    if not value or not re.fullmatch(r"\d{4}-\d{2}", value):
        raise BadRequest("month must be YYYY-MM.")
    try:
        return date(int(value[:4]), int(value[5:]), 1)
    except ValueError:
        raise BadRequest("month must be YYYY-MM.")


def _cents(qs, **filters) -> int:
    return qs.filter(**filters).aggregate(t=Coalesce(Sum("amount_cents"), 0))["t"]


def summarize(month: str) -> dict:
    start = parse_month(month)
    end = date(start.year + start.month // 12, start.month % 12 + 1, 1)
    # Only USD: we never add amounts across currencies.
    rows = Transaction.objects.filter(posted_on__gte=start, posted_on__lt=end, currency="USD")

    income = _cents(rows, direction="credit", category=INCOME)
    unclassified_credit = _cents(rows, direction="credit", category__isnull=True)

    # Everything else is spend: debits add, refunds (credits in a spend category) subtract.
    spend_rows = rows.exclude(direction="credit", category=INCOME).exclude(direction="credit", category__isnull=True)
    by_category = [
        {"category": g["category"], "spend_cents": g["debits"] - g["credits"]}
        for g in spend_rows.values("category").annotate(
            debits=Coalesce(Sum("amount_cents", filter=Q(direction="debit")), 0),
            credits=Coalesce(Sum("amount_cents", filter=Q(direction="credit")), 0),
        )
    ]
    by_category.sort(key=lambda g: (-g["spend_cents"], g["category"] or ""))
    spend = sum(g["spend_cents"] for g in by_category)

    # How much of each headline number is still pending, so the UI can say which one may change.
    # A pending credit with no category is in neither number (it's in unclassified_credit_cents).
    pending = spend_rows.filter(status="pending")
    pending_spend = _cents(pending, direction="debit") - _cents(pending, direction="credit")
    pending_income = _cents(rows, status="pending", direction="credit", category=INCOME)

    return {
        "month": start.strftime("%Y-%m"),
        "spend_cents": spend,
        "income_cents": income,
        "net_cents": income - spend,
        "pending_spend_cents": pending_spend,
        "pending_income_cents": pending_income,
        "uncategorized_cents": next((g["spend_cents"] for g in by_category if g["category"] is None), 0),
        "unclassified_credit_cents": unclassified_credit,
        "by_category": by_category,
    }


def months_with_data() -> list[str]:
    months = Transaction.objects.annotate(m=TruncMonth("posted_on")).values_list("m", flat=True).distinct()
    return sorted({m.strftime("%Y-%m") for m in months}, reverse=True)
