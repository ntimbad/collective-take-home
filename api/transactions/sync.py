"""Mirror Ledgerly into Postgres."""

from contextlib import contextmanager
from datetime import date, timedelta

from django.db import connection, transaction
from django.utils import timezone

from . import categories, vendor
from .models import SyncState, Transaction

STALE_AFTER = timedelta(seconds=60)
SYNC_LOCK_KEY = 7_202_612  # Postgres advisory lock id: only one sync crawls at a time

FIELDS = [
    "account_id", "posted_on", "amount_cents", "direction", "currency",
    "merchant", "category", "description", "status", "updated_at",
]


def to_model(row: dict) -> Transaction:
    return Transaction(
        id=row["id"],
        account_id=row["account_id"],
        posted_on=date.fromisoformat(row["posted_on"]),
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


def values(txn: Transaction) -> tuple:
    return tuple(getattr(txn, f) for f in FIELDS)


@contextmanager
def sync_lock(wait: bool):
    """Postgres advisory lock held for the whole sync, across threads and processes.
    Yields False if `wait` is False and another sync holds it."""
    with connection.cursor() as c:
        c.execute("SELECT pg_advisory_lock(%s)" if wait else "SELECT pg_try_advisory_lock(%s)", [SYNC_LOCK_KEY])
        got = True if wait else c.fetchone()[0]
    try:
        yield got
    finally:
        if got:
            with connection.cursor() as c:
                c.execute("SELECT pg_advisory_unlock(%s)", [SYNC_LOCK_KEY])


def sync_transactions(wait: bool = True, if_stale: bool = False) -> dict | None:
    """Run one sync. Only one runs at a time: with `wait`, queue behind a running sync, otherwise return None.
    With `if_stale`, return None if the cache turned fresh while we waited (another sync just finished)."""
    with sync_lock(wait) as got:
        if not got or (if_stale and is_fresh()):
            return None
        return _sync()


def _sync() -> dict:
    """Full crawl, confirm unseen rows, then write only what changed and delete in one DB transaction.
    All vendor calls happen before the DB is touched, so a failed crawl changes nothing."""
    crawl_started = timezone.now()
    try:
        rows = vendor.list_all()
    except vendor.VendorError:
        SyncState.objects.update_or_create(id=1, defaults={"last_attempt_ok": False})
        raise

    unique = {r["id"]: r for r in rows}  # dedupe: offset cursor can repeat rows
    local = {r[0]: r[1:] for r in Transaction.objects.values_list("id", *FIELDS)}
    gone = confirm_missing(unique, [i for i in local if i not in unique])

    # Write only new rows and rows whose content differs from ours. Comparing every field (not just
    # `updated_at`) means a difference in either direction is applied, so a bad vendor clock can't hide one.
    crawled = {txn_id: to_model(r) for txn_id, r in unique.items()}
    changed = {txn_id: m for txn_id, m in crawled.items() if local.get(txn_id) != values(m)}

    with transaction.atomic():
        # A recategorize can land while we crawl. Its row came from the vendor after our snapshot, so
        # skip any row written locally since the crawl started; the next sync picks it up again.
        # Locking first makes a PUT that arrives now wait, then write its (newer) row on top.
        # Only the changed rows are locked, so a quiet sync holds no row locks.
        written_during_crawl = {
            txn_id
            for txn_id, synced_at in Transaction.objects.select_for_update()
            .filter(id__in=changed.keys())
            .values_list("id", "synced_at")
            if synced_at >= crawl_started
        }
        models = [m for txn_id, m in changed.items() if txn_id not in written_during_crawl]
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


def is_fresh() -> bool:
    state = SyncState.objects.filter(id=1).first()
    return (
        state is not None
        and state.last_synced_at is not None
        and state.last_attempt_ok
        and timezone.now() - state.last_synced_at < STALE_AFTER
    )


def ensure_fresh() -> dict:
    """Resync if the cache is old or never synced. Never raises: serve the cache if the vendor is down.
    If another sync is already running, serve the cache instead of crawling twice. With no cache at all,
    wait for that sync so the member doesn't see "couldn't load"."""
    if not is_fresh():
        never_synced = sync_status()["last_synced_at"] is None
        try:
            sync_transactions(wait=never_synced, if_stale=True)
        except vendor.VendorError:
            pass
    return sync_status()
