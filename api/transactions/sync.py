"""Mirror Ledgerly into Postgres."""

import logging
from datetime import date, timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from . import categories, jobs, vendor
from .models import SyncJob, SyncState, Transaction, db_now

log = logging.getLogger(__name__)

# ASSUMPTION, not in the contract: a new row's `posted_on` is the day Ledgerly received it. Then new rows always land
# at the top of the list (newest first), and a recent crawl only needs the last couple of days. Edits and deletions
# of older rows wait for the nightly full crawl. A day of slack covers `posted_on` being the member's local date.
RECENT_DAYS = 2

FIELDS = [
    "account_id", "posted_on", "amount_cents", "direction", "currency",
    "merchant", "category", "description", "status", "updated_at",
]


class MalformedRow(vendor.VendorError):
    """Ledgerly sent a row that breaks its contract."""

    def __init__(self, problem: str):
        super().__init__(None, "vendor_error", f"Ledgerly sent a malformed row: {problem}")
        self.problem = problem


def _is_utf8(value: str) -> bool:
    try:
        value.encode()
        return True
    except UnicodeEncodeError:  # half of a surrogate pair, which JSON allows
        return False


def _row_id(row: dict) -> str:
    if not isinstance(row, dict):
        raise MalformedRow("not an object")
    txn_id = _text(row, "id", 64)
    if not txn_id:
        raise MalformedRow("id is empty")
    return txn_id


def _text(row: dict, field: str, max_length: int | None = None) -> str:
    value = row.get(field)
    if not isinstance(value, str):
        raise MalformedRow(f"{field} is {'missing' if value is None else 'not text'}")
    if "\0" in value or not _is_utf8(value):
        raise MalformedRow(f"{field} contains characters Postgres can't store")
    if max_length and len(value) > max_length:
        raise MalformedRow(f"{field} is too long")
    return value


def _one_of(row: dict, field: str, allowed: tuple) -> str:
    if row.get(field) not in allowed:
        raise MalformedRow(f"{field} is not one of {', '.join(allowed)}")
    return row[field]


def to_model(row: dict) -> Transaction:
    """Check a row against the contract. Raises MalformedRow, naming the field but not its value (it goes in logs)."""
    txn_id = _row_id(row)
    amount = row.get("amount_cents")
    if type(amount) is not int or not 0 <= amount < 2**63:  # `type`, because True is an int in Python
        raise MalformedRow("amount_cents is not a positive whole number")
    try:
        posted_on = date.fromisoformat(_text(row, "posted_on", 10))
    except ValueError:
        raise MalformedRow("posted_on is not a date")
    return Transaction(
        id=txn_id,
        account_id=_text(row, "account_id", 64),
        posted_on=posted_on,
        amount_cents=amount,
        direction=_one_of(row, "direction", ("debit", "credit")),
        currency=_text(row, "currency", 8),
        merchant=_text(row, "merchant"),
        category=None if row.get("category") is None else categories.normalize(_text(row, "category", 64)),
        description="" if row.get("description") is None else _text(row, "description"),
        status=_one_of(row, "status", ("pending", "posted")),
        updated_at=_text(row, "updated_at", 40),
    )


def parse(rows: list) -> tuple[dict[str, Transaction], dict[str, str]]:
    """Split rows into good ones by id, and problems by id. Deduped, because the offset cursor can repeat rows."""
    good, bad = {}, {}
    for i, row in enumerate(rows):
        try:
            txn = to_model(row)
            good[txn.id] = txn
        except MalformedRow as e:
            try:
                bad[_row_id(row)] = e.problem
            except MalformedRow:
                bad[f"row {i + 1}"] = e.problem
    return good, {k: v for k, v in bad.items() if k not in good}


def confirm_missing(candidate_ids, on_check=lambda: None) -> tuple[list[str], list[dict]]:
    """The offset cursor can skip a row if the list shifts mid-crawl, so check each unseen row
    with the vendor before deleting it.
    Returns the ids that are gone, and the rows that aren't.
    404 -> really deleted. 200 -> skipped by the crawl: keep it and refresh it.
    Any other error -> unsure: keep it."""
    gone, found = [], []
    for txn_id in candidate_ids:
        on_check()
        try:
            found.append(vendor.get(txn_id))
        except vendor.VendorError as e:
            if e.not_found:
                gone.append(txn_id)
    return gone, found


def values(txn: Transaction) -> tuple:
    return tuple(getattr(txn, f) for f in FIELDS)


def describe(skipped: dict[str, str]) -> str:
    if not skipped:
        return ""
    first = "; ".join(f"{txn_id}: {problem}" for txn_id, problem in list(skipped.items())[:5])
    return f"Skipped {len(skipped)} malformed: {first}" + ("; ..." if len(skipped) > 5 else "")


def sync_transactions(job: SyncJob | None = None, mode: str = "full") -> dict:
    """Full crawl, confirm unseen rows, then write only what changed and delete in one DB transaction.
    All vendor calls happen before the DB is touched, so a failed crawl changes nothing.
    With a job, renew its lease as we go and mark it succeeded in the transaction that saves the rows.
    `mode` is "full", or "recent" for the last RECENT_DAYS only. A job's own mode wins."""
    mode = job.mode if job else mode
    cutoff = timezone.now().date() - timedelta(days=RECENT_DAYS) if mode == "recent" else None
    crawl_started = db_now()  # the same clock that stamps synced_at
    rows = vendor.list_all(
        on_page=lambda pages: jobs.heartbeat(job, pages=pages) if job else None, stop_before=cutoff
    )

    crawled, skipped = parse(rows)
    if len(skipped) > len(rows) / 2:
        # Not a stray row: the format changed. Fail, so the member is told we're out of date.
        raise MalformedRow(f"{len(skipped)} of {len(rows)} rows are unreadable. {describe(skipped)}")

    local = {r[0]: r[1:] for r in Transaction.objects.values_list("id", *FIELDS)}
    # A malformed row was in the crawl, so it isn't missing: keep our last good copy. A recent crawl only looked as
    # far back as the cutoff, so older rows aren't missing either: we just didn't look.
    in_window = local if cutoff is None else Transaction.objects.filter(posted_on__gte=cutoff).values_list("id", flat=True)
    missing = [i for i in in_window if i not in crawled and i not in skipped]
    gone, found = confirm_missing(missing, on_check=lambda: jobs.heartbeat(job) if job else None)
    refreshed, also_skipped = parse(found)
    crawled |= refreshed
    skipped |= also_skipped
    if skipped:
        log.warning("%s", describe(skipped))

    # Write only new rows and rows whose content differs from ours. Comparing every field (not just
    # `updated_at`) means a difference in either direction is applied, so a bad vendor clock can't hide one.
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
        result = {"upserted": len(models), "deleted": deleted, "seen": len(rows), "skipped": len(skipped)}
        if job:  # before SyncState, the same lock order as jobs.fail, so the two can't deadlock
            jobs.succeed(job, {**result, "error": describe(skipped)})
        SyncState.objects.get_or_create(id=1)
        now = timezone.now()
        SyncState.objects.filter(id=1).update(
            last_synced_at=now,
            **({"last_full_synced_at": now} if cutoff is None else {}),
            last_attempt_ok=True,
            skipped=len(skipped),
            data_version=F("data_version") + (1 if models or deleted else 0),
        )
    return result
