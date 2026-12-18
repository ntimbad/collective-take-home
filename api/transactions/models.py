from django.db import models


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
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["posted_on"]),
            models.Index(fields=["category"]),
            models.Index(fields=["posted_on", "id"]),
        ]


class SyncState(models.Model):
    """Singleton (pk=1): when the cache last matched the vendor, and whether the last attempt worked."""

    id = models.IntegerField(primary_key=True, default=1)
    last_synced_at = models.DateTimeField(null=True)
    last_attempt_ok = models.BooleanField(default=True)
