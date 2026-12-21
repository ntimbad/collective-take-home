from django.db import connection, models


class ClockTimestamp(models.Func):
    """Postgres's clock right now. Its NOW() is different: that's when the transaction started."""

    template = "clock_timestamp()"
    output_field = models.DateTimeField()


def db_now():
    with connection.cursor() as c:
        c.execute("SELECT clock_timestamp()")
        return c.fetchone()[0]


class DbSavedAtField(models.DateTimeField):
    """Like auto_now, but stamped by Postgres. The web server and the worker have separate clocks, and sync
    compares this with when its crawl started (see sync.py). Re-read the row to get the value after a save."""

    def pre_save(self, instance, add):
        return ClockTimestamp()


class Transaction(models.Model):
    """Local cache of a Ledgerly transaction. The vendor is the source of truth."""

    id = models.CharField(primary_key=True, max_length=64)
    account_id = models.CharField(max_length=64)
    posted_on = models.DateField()  # member's local date, no tz conversion
    amount_cents = models.BigIntegerField()  # always positive; see direction
    direction = models.CharField(max_length=6)  # debit | credit
    currency = models.CharField(max_length=8)
    merchant = models.TextField()
    category = models.CharField(max_length=64, null=True, blank=True)  # NULL = uncategorized
    description = models.TextField(blank=True, default="")
    status = models.CharField(max_length=8)  # pending | posted
    updated_at = models.CharField(max_length=40)  # vendor timestamp, kept verbatim
    synced_at = DbSavedAtField()

    class Meta:
        indexes = [
            models.Index(fields=["posted_on", "id"]),  # the list, date ranges, the monthly summary
            models.Index(fields=["category", "posted_on", "id"]),  # the list filtered by category
        ]


class SyncState(models.Model):
    """Singleton (pk=1): when the cache last matched the vendor, and whether the last attempt worked."""

    id = models.IntegerField(primary_key=True, default=1)
    last_synced_at = models.DateTimeField(null=True)  # any good sync, recent or full
    last_full_synced_at = models.DateTimeField(null=True)  # the last good full crawl
    last_attempt_ok = models.BooleanField(default=True)
    data_version = models.BigIntegerField(default=0)  # goes up when a sync changes any row
    skipped = models.IntegerField(default=0)  # malformed rows in the last good sync


class SyncJob(models.Model):
    """One sync. A job runs once: a retry is a new job, so the table is also the history. See jobs.py."""

    state = models.CharField(max_length=9, default="queued")  # queued | running | succeeded | failed
    reason = models.CharField(max_length=8)  # startup | read | refresh | retry | nightly
    mode = models.CharField(max_length=6, default="recent")  # recent: the last 2 days only | full: everything
    run_at = models.DateTimeField()  # don't start before this
    lease_expires_at = models.DateTimeField(null=True)  # a running job is presumed dead after this
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    pages = models.IntegerField(default=0)
    seen = models.IntegerField(default=0)
    upserted = models.IntegerField(default=0)
    deleted = models.IntegerField(default=0)
    skipped = models.IntegerField(default=0)
    error = models.TextField(blank=True, default="")  # why it failed, or which rows it skipped

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["state"], condition=models.Q(state="queued"), name="one_queued_sync"),
            models.UniqueConstraint(fields=["state"], condition=models.Q(state="running"), name="one_running_sync"),
        ]
