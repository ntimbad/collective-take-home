"""Suggest a category for an uncategorized transaction. Never applied automatically: the member accepts.

Tiers, first answer wins:
  1. history - the member's own past choices for the same merchant
  2. rules   - a small table of well-known merchants
  3. llm     - only when SUGGEST_LLM_ENABLED is true (off by default)
"""

import re
from collections import defaultdict

from django.conf import settings
from django.db.models import Count, Max

from ..models import Transaction
from .rules import MERCHANT_RULES

LEGAL_SUFFIXES = {"inc", "llc", "ltd", "co", "corp", "corporation", "company"}


def normalize(merchant: str) -> str:
    words = re.sub(r"[^\w\s]", " ", (merchant or "").lower()).split()
    while words and words[-1] in LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def build_history() -> dict:
    """normalized merchant -> {category: (count, latest updated_at)}, from categorized rows.
    Built once per request, then reused for every row. Postgres does the counting, so we load one row per
    merchant and category, not one per transaction."""
    history = defaultdict(dict)
    groups = (
        Transaction.objects.filter(category__isnull=False)
        .values_list("merchant", "category")
        .annotate(n=Count("id"), last=Max("updated_at"))
    )
    for merchant, category, n, last in groups:
        options = history[normalize(merchant)]  # "Figma" and "Figma, Inc." share one entry
        count, latest = options.get(category, (0, ""))
        options[category] = (count + n, max(latest, last))
    return history


def _from_history(txn, history) -> dict | None:
    options = history.get(normalize(txn.merchant))
    if not options:
        return None
    # Most common wins; a tie goes to the most recently categorized.
    category, (count, _) = max(options.items(), key=lambda kv: kv[1])
    times = "once" if count == 1 else f"{count} times"
    return {"category": category, "source": "history", "reason": f"You categorized {txn.merchant} as {category} {times}"}


def _from_rules(txn) -> dict | None:
    name = normalize(txn.merchant)
    for key, category in MERCHANT_RULES.items():
        if name == key or name.startswith(key + " "):
            return {"category": category, "source": "rule", "reason": "Known merchant"}
    return None


def _from_llm(txn, llm) -> dict | None:
    if not settings.SUGGEST_LLM_ENABLED:
        return None
    if llm is None:
        from .llm import default_client

        llm = default_client()
    from .. import categories

    try:
        category = llm.classify(txn.merchant, txn.description, txn.amount_cents, txn.direction)
    except Exception:  # any LLM failure just means no suggestion
        return None
    if not categories.is_valid(category):
        return None
    return {"category": category, "source": "llm", "reason": "Suggested by AI"}


def suggest(txn, history=None, llm=None) -> dict | None:
    from .. import categories

    if history is None:
        history = build_history()
    # Tiers run lazily in order. A suggestion we wouldn't let the member save (income on a debit)
    # is skipped, and the next tier gets a turn.
    for tier in (lambda: _from_history(txn, history), lambda: _from_rules(txn), lambda: _from_llm(txn, llm)):
        s = tier()
        if s and categories.allowed_for(s["category"], txn.direction):
            return s
    return None
