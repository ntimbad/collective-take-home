"""Change a transaction's category. Ledgerly first, then our row from Ledgerly's response."""

from . import categories, vendor
from .models import Transaction
from .sync import to_model


class NotFound(Exception):
    pass


def recategorize(txn_id: str, category) -> Transaction:
    """Raises ValueError (category not in our list, or income on a debit), NotFound, or VendorError
    (local row unchanged)."""
    if category is not None and not categories.is_valid(category):
        raise ValueError(f"Unknown category '{category}'.")

    txn = Transaction.objects.filter(id=txn_id).first()
    if txn is None:
        raise NotFound(txn_id)
    if not categories.allowed_for(category, txn.direction):
        raise ValueError("Only money coming in can be income.")
    if txn.category == category:
        return txn  # nothing to change; don't call the vendor

    try:
        row = vendor.update(txn_id, {"category": category})
    except vendor.VendorError as e:
        if e.not_found:  # deleted upstream: drop our copy too
            txn.delete()
            raise NotFound(txn_id) from e
        raise

    to_model(row).save()
    return Transaction.objects.get(id=txn_id)  # re-read so fields are typed (dates, not strings)
