"""The sync queue, in Postgres. Two partial unique indexes on SyncJob do the heavy lifting: at most one job is
queued (so page loads don't pile up) and at most one is running (so we never crawl Ledgerly twice at once)."""

from datetime import datetime, time, timedelta, timezone as dt_timezone

from django.conf import settings

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from .models import SyncJob, SyncState

OLD_AFTER = timedelta(seconds=60)  # a read adds a job when the copy is older than this
LEASE = timedelta(seconds=60)
STUCK_AFTER = timedelta(seconds=60)  # a due job nobody runs for this long means the worker is down
RETRY_BASE = timedelta(seconds=30)
RETRY_MAX = timedelta(minutes=10)
KEEP_HISTORY = timedelta(days=7)
FULL_OVERDUE_AFTER = timedelta(hours=26)  # a missed nightly crawl runs at the next sync


class LeaseLost(Exception):
    """The job was taken from us: our lease expired and another worker gave up on us. Write nothing."""


def full_crawl_needed(now: datetime) -> bool:
    """No full crawl has worked in the last 26 hours: the first sync, or the nightly one was missed."""
    return not SyncJob.objects.filter(mode="full", state="succeeded", finished_at__gt=now - FULL_OVERDUE_AFTER).exists()


def enqueue(reason: str, delay: timedelta = timedelta(0), full: bool = False) -> SyncJob:
    """Add a job, or return the one already queued. Refresh and startup move a waiting job up to now.
    The nightly job is a full crawl, and so is any job when a full crawl is overdue or `full` is asked for.
    The rest are recent."""
    while True:
        now = timezone.now()
        mode = "full" if full or reason == "nightly" or full_crawl_needed(now) else "recent"
        SyncJob.objects.bulk_create([SyncJob(reason=reason, mode=mode, run_at=now + delay)], ignore_conflicts=True)
        if reason in ("refresh", "startup"):
            SyncJob.objects.filter(state="queued", run_at__gt=now).update(run_at=now, reason=reason)
        if mode == "full":  # a full crawl covers a recent one, not the other way round
            SyncJob.objects.filter(state="queued").update(mode="full")
        job = SyncJob.objects.filter(state="queued").first()
        if job:
            return job
        # A worker claimed it between the insert and the read. Its crawl may have started before we asked, so go again.


def last_nightly_time(now: datetime) -> datetime:
    today = datetime.combine(now.date(), time(settings.NIGHTLY_SYNC_HOUR_UTC), tzinfo=dt_timezone.utc)
    return today if now >= today else today - timedelta(days=1)


def enqueue_nightly_if_due() -> SyncJob | None:
    """The worker calls this each time round. Queues a full crawl once after each nightly hour, unless one (for
    any reason, such as startup) was already asked for since then. Returns it while it's still queued."""
    since = last_nightly_time(timezone.now())
    if SyncJob.objects.filter(mode="full", created_at__gte=since).exists():
        return SyncJob.objects.filter(state="queued", mode="full").first()
    return enqueue("nightly")


def claim() -> SyncJob | None:
    """Take the due job, if there is one and nothing else is running."""
    now = timezone.now()
    for dead in SyncJob.objects.filter(state="running", lease_expires_at__lt=now):
        try:
            fail(dead, "The worker stopped responding.", retry_in=timedelta(0))
        except LeaseLost:
            pass  # another worker got here first
    if SyncJob.objects.filter(state="running").exists():
        return None
    try:
        with transaction.atomic():
            job = (
                SyncJob.objects.select_for_update(skip_locked=True)
                .filter(state="queued", run_at__lte=timezone.now())
                .first()
            )
            if job is None:
                return None
            job.state = "running"
            job.started_at = timezone.now()
            job.lease_expires_at = job.started_at + LEASE
            job.save()
            return job
    except IntegrityError:  # one_running_sync: another worker started a job since we checked
        return None


def _update_running(job: SyncJob, **fields) -> None:
    """Every write by a worker goes through here, so one that lost its lease can't change anything."""
    if not SyncJob.objects.filter(id=job.id, state="running").update(**fields):
        raise LeaseLost(job.id)


def heartbeat(job: SyncJob, **progress) -> None:
    _update_running(job, lease_expires_at=timezone.now() + LEASE, **progress)


def succeed(job: SyncJob, result: dict) -> None:
    """Call this in the transaction that saves the rows, so a lost lease rolls them back."""
    now = timezone.now()
    _update_running(job, state="succeeded", finished_at=now, **result)
    SyncJob.objects.filter(finished_at__lt=now - KEEP_HISTORY).delete()


def retry_delay(failures: int) -> timedelta:
    # Cap the exponent too, or a long outage overflows timedelta.
    return min(RETRY_BASE * 2 ** min(max(failures, 1) - 1, 10), RETRY_MAX)


def fail(job: SyncJob, error: str, retry_in: timedelta | None = None) -> None:
    """Record the failure and queue a retry, waiting longer after each failure in a row."""
    with transaction.atomic():
        _update_running(job, state="failed", finished_at=timezone.now(), error=error)
        SyncState.objects.update_or_create(id=1, defaults={"last_attempt_ok": False})
        if retry_in is None:
            last_ok = SyncJob.objects.filter(state="succeeded").order_by("-id").first()
            # Clicking Refresh during an outage shouldn't push our own retry further away.
            failed = SyncJob.objects.filter(state="failed", id__gt=last_ok.id if last_ok else 0)
            failures = failed.exclude(reason="refresh").count()
            retry_in = retry_delay(failures)
        enqueue("retry", retry_in, full=job.mode == "full")  # a failed full crawl must not come back as recent


def status() -> dict:
    now = timezone.now()
    # Jobs before state. The other way round, a sync that commits in between looks finished with nothing new.
    active = {j.state: j for j in SyncJob.objects.filter(state__in=["queued", "running"])}
    last_finished = SyncJob.objects.aggregate(t=Max("finished_at"))["t"]
    state = SyncState.objects.filter(id=1).first() or SyncState()
    running, queued = active.get("running"), active.get("queued")
    if running:
        stuck = running.lease_expires_at < now - STUCK_AFTER
    elif queued:  # it may have been waiting behind a long run, so count from when that ended
        stuck = max(queued.run_at, last_finished or queued.run_at) < now - STUCK_AFTER
    else:
        stuck = False
    return {
        "last_synced_at": state.last_synced_at,
        "last_full_synced_at": state.last_full_synced_at,
        "stale": state.last_synced_at is None or not state.last_attempt_ok or stuck,
        "syncing": running is not None or (queued is not None and queued.run_at <= now),
        "data_version": state.data_version,
        "skipped": state.skipped,
    }


def request_sync_if_old() -> dict:
    """For reads: ask for a sync if our copy is old, and don't wait for it."""
    current = status()
    last = current["last_synced_at"]
    old = last is None or timezone.now() - last > OLD_AFTER
    if old and not SyncJob.objects.filter(state__in=["queued", "running"]).exists():
        enqueue("read")
        return status()
    return current
