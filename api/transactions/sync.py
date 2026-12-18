"""Mirror Ledgerly into Postgres."""

from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from . import categories, vendor
from .models import SyncState, Transaction

STALE_AFTER = timedelta(seconds=60)

FIELDS = [
    "account_id", "posted_on", "amount_cents", "direction", "currency",
    "merchant", "category", "description", "status", "updated_at",
]


def to_model(row: dict) -> Transaction:
    return Transaction(
        id=row["id"],
        account_id=row["account_id"],
        posted_on=row["posted_on"],
        amount_cents=row["amount_cents"],
        direction=row["direction"],
        currency=row["currency"],
        merchant=row["merchant"],
        category=categories.normalize(row.get("category")),
        description=row.get("description") or "",
        status=row["status"],
        updated_at=row["updated_at"],
    )


def confirm_missing(unique: dict, candidate_ids) -> list[str]:
    """The offset cursor can skip a row if the list shifts mid-crawl, so check each unseen row
    with the vendor before deleting it.
    404 -> really deleted. 200 -> skipped by the crawl: keep it and refresh it in `unique`.
    Any other error -> unsure: keep it."""
    gone = []
    for txn_id in candidate_ids:
        try:
            unique[txn_id] = vendor.get(txn_id)
        except vendor.VendorError as e:
            if e.not_found:
                gone.append(txn_id)
    return gone


def _newer(local: str | None, crawled: str) -> bool:
    """True if our row's `updated_at` is strictly later than the crawled one. If either can't be parsed,
    trust the vendor (False)."""
    if not local:
        return False
    try:
        return datetime.fromisoformat(local) > datetime.fromisoformat(crawled)
    except (TypeError, ValueError):
        return False


def sync_transactions() -> dict:
    """Full crawl, confirm unseen rows, then upsert and delete in one DB transaction.
    All vendor calls happen before the DB is touched, so a failed crawl changes nothing."""
    try:
        rows = vendor.list_all()
    except vendor.VendorError:
        SyncState.objects.update_or_create(id=1, defaults={"last_attempt_ok": False})
        raise

    unique = {r["id"]: r for r in rows}  # dedupe: offset cursor can repeat rows
    candidates = list(Transaction.objects.exclude(id__in=unique.keys()).values_list("id", flat=True))
    gone = confirm_missing(unique, candidates)

    with transaction.atomic():
        # A recategorize can land while we crawl. Lock our rows and keep any that are newer than the
        # crawled copy, so an old snapshot doesn't undo the member's change. A PUT that arrives now
        # waits for the lock and then writes its (newer) row on top.
        local = dict(
            Transaction.objects.select_for_update().filter(id__in=unique.keys()).values_list("id", "updated_at")
        )
        models = [to_model(r) for r in unique.values() if not _newer(local.get(r["id"]), r["updated_at"])]
        Transaction.objects.bulk_create(
            models, update_conflicts=True, unique_fields=["id"], update_fields=FIELDS + ["synced_at"]
        )
        deleted, _ = Transaction.objects.filter(id__in=gone).delete()
        SyncState.objects.update_or_create(
            id=1, defaults={"last_synced_at": timezone.now(), "last_attempt_ok": True}
        )
    return {"upserted": len(models), "deleted": deleted, "seen": len(rows)}


def sync_status() -> dict:
    state = SyncState.objects.filter(id=1).first()
    if state is None or state.last_synced_at is None:
        return {"last_synced_at": None, "stale": True}
    return {"last_synced_at": state.last_synced_at, "stale": not state.last_attempt_ok}


def ensure_fresh() -> dict:
    """Resync if the cache is old or never synced. Never raises: serve the cache if the vendor is down."""
    state = SyncState.objects.filter(id=1).first()
    fresh = (
        state is not None
        and state.last_synced_at is not None
        and state.last_attempt_ok
        and timezone.now() - state.last_synced_at < STALE_AFTER
    )
    if not fresh:
        try:
            sync_transactions()
        except vendor.VendorError:
            pass
    return sync_status()
