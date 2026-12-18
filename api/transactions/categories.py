"""The single category list. Uncategorized is NULL, not a value here."""

CATEGORIES = ["meals", "software", "travel", "office", "taxes", "other", "income"]


def is_valid(category) -> bool:
    return category in CATEGORIES


def allowed_for(category, direction: str) -> bool:
    """Only money coming in can be income. We don't support negative income (e.g. refunding a client)."""
    return not (category == "income" and direction == "debit")


def normalize(category):
    """null / empty / whitespace -> None, otherwise stripped string."""
    if category is None:
        return None
    category = str(category).strip()
    return category or None
