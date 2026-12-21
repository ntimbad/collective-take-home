from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from transactions import jobs, sync, vendor, worker
from transactions.models import SyncJob, SyncState, Transaction


def row(i, **kw):
    base = {
        "id": f"txn_{i:06d}", "account_id": "acc", "posted_on": "2026-10-01",
        "amount_cents": 100, "direction": "debit", "currency": "USD", "merchant": "M",
        "category": None, "description": "", "status": "posted", "updated_at": "2026-10-01T00:00:00Z",
    }
    base.update(kw)
    return base


def patch_list(rows=None, exc=None):
    return mock.patch.object(vendor, "list_all", side_effect=exc, return_value=rows)


def patch_get(result=None, exc=None):
    return mock.patch.object(vendor, "get", side_effect=exc, return_value=result)


class SyncTests(TestCase):
    def test_upsert_is_idempotent(self):
        with patch_list([row(1), row(2)]):
            first = sync.sync_transactions()
            second = sync.sync_transactions()
        self.assertEqual(first, {"upserted": 2, "deleted": 0, "seen": 2, "skipped": 0})
        self.assertEqual(second, {"upserted": 0, "deleted": 0, "seen": 2, "skipped": 0})
        self.assertEqual(Transaction.objects.count(), 2)

    def test_upsert_updates_changed_fields(self):
        with patch_list([row(1, category="meals")]):
            sync.sync_transactions()
        with patch_list([row(1, category="travel")]):
            sync.sync_transactions()
        self.assertEqual(Transaction.objects.get(id="txn_000001").category, "travel")

    def test_crawl_does_not_undo_change_saved_mid_crawl(self):
        with patch_list([row(1)]):
            sync.sync_transactions()

        def crawl_then_member_recategorizes(**crawl_options):
            snapshot = [row(1, category=None)]  # crawled before the change
            sync.to_model(row(1, category="travel", updated_at="2026-12-17T10:00:00Z")).save()  # recategorize
            return snapshot

        with mock.patch.object(vendor, "list_all", side_effect=crawl_then_member_recategorizes):
            result = sync.sync_transactions()
        self.assertEqual(Transaction.objects.get(id="txn_000001").category, "travel")
        self.assertEqual(result["upserted"], 0)

    def test_crawl_does_not_undo_change_when_clocks_disagree(self):
        """The worker and the web server can be on different machines, so only Postgres's clock counts."""
        real_now = timezone.now
        for minutes in (-5, 5):  # web server's clock slow, then fast
            Transaction.objects.all().delete()
            with patch_list([row(1)]):
                sync.sync_transactions()

            def crawl_then_member_recategorizes(**crawl_options):
                skewed = mock.patch.object(timezone, "now", lambda: real_now() + timedelta(minutes=minutes))
                with skewed:
                    sync.to_model(row(1, category="travel")).save()
                return [row(1, category=None)]

            with mock.patch.object(vendor, "list_all", side_effect=crawl_then_member_recategorizes):
                sync.sync_transactions()
            self.assertEqual(Transaction.objects.get(id="txn_000001").category, "travel", minutes)

            # The next sync isn't blocked by the stamp: Ledgerly's value applies again.
            with patch_list([row(1, category="meals")]):
                sync.sync_transactions()
            self.assertEqual(Transaction.objects.get(id="txn_000001").category, "meals", minutes)

    def test_crawl_applies_vendor_value_even_with_older_timestamp(self):
        # Local row was written before this crawl: the vendor wins, whatever the timestamps say.
        with patch_list([row(1, category="travel", updated_at="2026-12-17T10:00:00Z")]):
            sync.sync_transactions()
        with patch_list([row(1, category=None, status="pending", updated_at="2026-10-01T00:00:00Z")]):
            sync.sync_transactions()
        t = Transaction.objects.get(id="txn_000001")
        self.assertEqual((t.category, t.status), (None, "pending"))

    def test_deletes_rows_confirmed_gone_upstream(self):
        with patch_list([row(1), row(2)]):
            sync.sync_transactions()
        with patch_list([row(1)]), patch_get(exc=vendor.VendorError(404, "not_found", "gone")) as g:
            result = sync.sync_transactions()
        g.assert_called_once_with("txn_000002")
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(list(Transaction.objects.values_list("id", flat=True)), ["txn_000001"])

    def test_keeps_and_refreshes_row_skipped_by_crawl(self):
        # Offset cursor shifted mid-crawl: row 2 still exists but the crawl missed it.
        with patch_list([row(1), row(2, category="meals")]):
            sync.sync_transactions()
        with patch_list([row(1)]), patch_get(row(2, category="travel")):
            result = sync.sync_transactions()
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(Transaction.objects.get(id="txn_000002").category, "travel")

    def test_keeps_row_when_confirmation_fails(self):
        with patch_list([row(1), row(2)]):
            sync.sync_transactions()
        with patch_list([row(1)]), patch_get(exc=vendor.VendorError(None, "vendor_unavailable", "timeout")):
            result = sync.sync_transactions()
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(Transaction.objects.count(), 2)

    def test_keeps_row_on_vendor_http_error_other_than_404(self):
        with patch_list([row(1), row(2)]):
            sync.sync_transactions()
        with patch_list([row(1)]), patch_get(exc=vendor.VendorError(500, "vendor_error", "boom")):
            result = sync.sync_transactions()
        self.assertEqual(result["deleted"], 0)
        self.assertTrue(Transaction.objects.filter(id="txn_000002").exists())

    def test_mixed_candidates_each_handled_independently(self):
        with patch_list([row(1), row(2), row(3), row(4)]):
            sync.sync_transactions()

        def fake_get(txn_id):
            if txn_id == "txn_000002":
                raise vendor.VendorError(404, "not_found", "gone")
            if txn_id == "txn_000003":
                return row(3, category="travel")
            raise vendor.VendorError(None, "vendor_unavailable", "timeout")

        with patch_list([row(1)]), mock.patch.object(vendor, "get", side_effect=fake_get) as g:
            result = sync.sync_transactions()
        self.assertEqual(g.call_count, 3)
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(
            dict(Transaction.objects.values_list("id", "category")),
            {"txn_000001": None, "txn_000003": "travel", "txn_000004": None},
        )

    def test_refreshed_row_is_normalized(self):
        with patch_list([row(1), row(2, category="meals")]):
            sync.sync_transactions()
        with patch_list([row(1)]), patch_get(row(2, category="  ")):
            sync.sync_transactions()
        self.assertIsNone(Transaction.objects.get(id="txn_000002").category)

    def test_failed_crawl_makes_no_confirmation_calls(self):
        with patch_list([row(1), row(2)]):
            sync.sync_transactions()
        with patch_list(exc=vendor.VendorError(None, "vendor_unavailable", "down")), patch_get() as g:
            with self.assertRaises(vendor.VendorError):
                sync.sync_transactions()
        g.assert_not_called()

    def test_no_confirmation_calls_when_nothing_missing(self):
        with patch_list([row(1)]):
            sync.sync_transactions()
        with patch_list([row(1)]), patch_get() as g:
            sync.sync_transactions()
        g.assert_not_called()

    def test_failed_crawl_deletes_nothing(self):
        with patch_list([row(1), row(2)]):
            sync.sync_transactions()
        with patch_list(exc=vendor.VendorError(None, "vendor_unavailable", "down")):
            with self.assertRaises(vendor.VendorError):
                sync.sync_transactions()
        self.assertEqual(Transaction.objects.count(), 2)

    def test_normalizes_category(self):
        with patch_list([row(1, category=""), row(2, category="   "), row(3, category=None), row(4, category=" meals ")]):
            sync.sync_transactions()
        cats = dict(Transaction.objects.values_list("id", "category"))
        self.assertEqual(cats, {"txn_000001": None, "txn_000002": None, "txn_000003": None, "txn_000004": "meals"})

    def test_dedupes_repeated_rows(self):
        with patch_list([row(1), row(1), row(2)]):
            result = sync.sync_transactions()
        self.assertEqual(result["upserted"], 2)
        self.assertEqual(Transaction.objects.count(), 2)

    def test_unchanged_sync_writes_nothing(self):
        with patch_list([row(1), row(2)]):
            sync.sync_transactions()
        before = dict(Transaction.objects.values_list("id", "synced_at"))
        with patch_list([row(1), row(2, category="")]):  # "" normalizes to the NULL we already have
            result = sync.sync_transactions()
        self.assertEqual(result["upserted"], 0)
        self.assertEqual(dict(Transaction.objects.values_list("id", "synced_at")), before)

    def test_writes_only_the_changed_row(self):
        with patch_list([row(1), row(2), row(3)]):
            sync.sync_transactions()
        with patch_list([row(1), row(2, merchant="Figma"), row(3)]):
            result = sync.sync_transactions()
        self.assertEqual(result["upserted"], 1)
        self.assertEqual(Transaction.objects.get(id="txn_000002").merchant, "Figma")

    def test_change_with_same_updated_at_is_still_applied(self):
        # We compare content, not just updated_at, so a vendor that forgets to bump it can't hide a change.
        with patch_list([row(1, category="meals")]):
            sync.sync_transactions()
        with patch_list([row(1, category="travel")]):  # same updated_at as before
            result = sync.sync_transactions()
        self.assertEqual(result["upserted"], 1)
        self.assertEqual(Transaction.objects.get(id="txn_000001").category, "travel")


class EndpointTests(TestCase):
    def make_copy_old(self):
        with patch_list([row(1)]):
            sync.sync_transactions()
        SyncState.objects.update(last_synced_at=timezone.now() - timedelta(minutes=5))

    def test_reads_never_call_the_vendor(self):
        self.make_copy_old()
        with mock.patch.object(vendor, "_request", side_effect=AssertionError("a page load called Ledgerly")):
            for path in ("/api/transactions", "/api/summary?month=2026-10", "/api/review"):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200, path)
                self.assertTrue(r.json()["syncing"], path)
                self.assertFalse(r.json()["stale"], path)
                self.assertEqual(r.json()["data_version"], 1, path)
        self.assertEqual(SyncJob.objects.count(), 1)

    def test_never_synced_503_and_job_queued(self):
        r = self.client.get("/api/transactions")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"]["code"], "vendor_unavailable")
        self.assertEqual(SyncJob.objects.get().state, "queued")

    def test_serves_stale_copy_after_a_failed_sync(self):
        self.make_copy_old()
        jobs.enqueue("read")
        with patch_list(exc=vendor.VendorError(None, "vendor_unavailable", "down")):
            worker.run_once()
        r = self.client.get("/api/transactions")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["stale"])
        self.assertEqual(len(r.json()["results"]), 1)

    def test_post_sync_returns_202_and_job(self):
        r = self.client.post("/api/sync")
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.json()["state"], "queued")
        with patch_list([row(1)]):
            worker.run_once()
        job = self.client.get(f"/api/sync/jobs/{r.json()['id']}").json()
        self.assertEqual((job["state"], job["upserted"], job["error"]), ("succeeded", 1, ""))

    def test_unknown_job_404(self):
        r = self.client.get("/api/sync/jobs/999999")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"]["code"], "not_found")

    def test_status_endpoint(self):
        self.make_copy_old()
        r = self.client.get("/api/sync/status")
        self.assertEqual(set(r.json()), {"last_synced_at", "last_full_synced_at", "stale", "syncing", "data_version", "skipped"})
        self.assertFalse(SyncJob.objects.exists())  # checking the status doesn't ask for a sync

    def test_categories(self):
        body = self.client.get("/api/categories").json()
        self.assertIn("other", body["categories"])
        self.assertNotIn("uncategorized", body["categories"])


class StartupCommandTests(TestCase):
    def run_command(self):
        out, err = StringIO(), StringIO()
        call_command("sync_transactions", stdout=out, stderr=err)
        return out.getvalue() + err.getvalue()

    def test_syncs_before_the_server_starts(self):
        with patch_list([row(1)]):
            self.assertIn("succeeded", self.run_command())
        self.assertEqual(Transaction.objects.count(), 1)

    def test_survives_vendor_down(self):
        with patch_list(exc=vendor.VendorError(None, "vendor_unavailable", "down")):
            self.assertIn("failed", self.run_command())
        self.assertEqual(SyncJob.objects.get(state="queued").reason, "retry")
