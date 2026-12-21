from unittest import mock

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from transactions import jobs, vendor, worker
from transactions.models import SyncJob, SyncState, Transaction
from transactions.tests.test_sync import patch_list, row


def vendor_down():
    return patch_list(exc=vendor.VendorError(None, "vendor_unavailable", "Vendor unreachable"))


class WorkerTests(TestCase):
    def run_job(self):
        jobs.enqueue("nightly")  # a full crawl, so missing rows are checked
        return worker.run_once()

    def version(self):
        return SyncState.objects.get(id=1).data_version

    def test_nothing_due_returns_none(self):
        self.assertIsNone(worker.run_once())

    def test_run_once_saves_rows_and_result(self):
        pages = [
            {"data": [row(1), row(2)], "next_cursor": "2"},
            {"data": [row(3)], "next_cursor": None},
        ]
        with mock.patch.object(vendor, "_request", side_effect=pages):
            job = self.run_job()
        self.assertEqual((job.state, job.pages, job.seen, job.upserted, job.deleted), ("succeeded", 2, 3, 3, 0))
        self.assertIsNotNone(job.finished_at)
        self.assertEqual(Transaction.objects.count(), 3)
        self.assertFalse(jobs.status()["stale"])

    def test_data_version_only_moves_on_change(self):
        with patch_list([row(1)]):
            self.run_job()
            first = self.version()
            self.run_job()
        self.assertEqual(first, 1)
        self.assertEqual(self.version(), first)

    def test_vendor_down_fails_and_queues_retry(self):
        with patch_list([row(1)]):
            self.run_job()
        with vendor_down():
            job = self.run_job()
        self.assertEqual(job.state, "failed")
        self.assertIn("Vendor unreachable", job.error)
        self.assertEqual(Transaction.objects.count(), 1)
        self.assertEqual(SyncJob.objects.get(state="queued").reason, "retry")
        self.assertTrue(jobs.status()["stale"])

    def test_unexpected_crash_fails_the_job_not_the_worker(self):
        with mock.patch.object(vendor, "_request", return_value={"rows": []}), \
                self.assertLogs("transactions.worker", "ERROR"):
            job = self.run_job()
        self.assertEqual(job.state, "failed")
        self.assertIn("data", job.error)

    def test_lost_lease_writes_nothing(self):
        with patch_list([row(1)]):
            self.run_job()
        version = self.version()

        def stall_past_the_lease(**crawl_options):
            SyncJob.objects.filter(state="running").update(state="failed", error="another worker gave up on us")
            return [row(1, category="travel"), row(2)]

        with mock.patch.object(vendor, "list_all", side_effect=stall_past_the_lease), \
                self.assertLogs("transactions.worker", "WARNING"):
            job = self.run_job()
        self.assertEqual((job.state, job.error), ("failed", "another worker gave up on us"))
        self.assertEqual(list(Transaction.objects.values_list("id", "category")), [("txn_000001", None)])
        self.assertEqual(self.version(), version)
        self.assertFalse(SyncJob.objects.filter(state="queued").exists())  # the new owner decides what's next

    def test_lease_renewed_while_confirming_missing_rows(self):
        with patch_list([row(1), row(2)]):
            self.run_job()
        with patch_list([]), mock.patch.object(vendor, "get", side_effect=lambda i: row(int(i[-1]))), \
                mock.patch.object(jobs, "heartbeat") as beat:
            self.run_job()
        self.assertEqual(beat.call_count, 2)

    def test_locks_the_job_before_the_state(self):
        """Same order as jobs.fail, so a stalled worker and the one replacing it can't deadlock."""
        with patch_list([row(1)]):
            self.run_job()
            jobs.enqueue("refresh")
            with CaptureQueriesContext(connection) as queries:
                worker.run_once()
        updates = [q["sql"].split('"')[1] for q in queries if q["sql"].startswith("UPDATE")]
        self.assertEqual(updates[-2:], ["transactions_syncjob", "transactions_syncstate"])


class MalformedRowTests(TestCase):
    """One bad row from Ledgerly shouldn't stop every other row from syncing."""

    def sync(self, rows, logs=True):
        jobs.enqueue("nightly")
        with patch_list(rows):
            if not logs:
                return worker.run_once()
            with self.assertLogs("transactions", "WARNING"):
                return worker.run_once()

    def without(self, i, field):
        r = row(i)
        del r[field]
        return r

    def test_bad_row_is_skipped_and_the_rest_saved(self):
        job = self.sync([row(1), self.without(2, "posted_on"), row(3)])
        self.assertEqual((job.state, job.seen, job.upserted, job.skipped), ("succeeded", 3, 2, 1))
        self.assertIn("txn_000002", job.error)
        self.assertIn("posted_on", job.error)
        self.assertEqual(set(Transaction.objects.values_list("id", flat=True)), {"txn_000001", "txn_000003"})
        self.assertFalse(jobs.status()["stale"])

    def test_every_kind_of_bad_value_is_skipped(self):
        bad = [
            {"posted_on": "2026-13-01"}, {"posted_on": None}, {"posted_on": 20261001},
            {"amount_cents": "100"}, {"amount_cents": 1.5}, {"amount_cents": -1}, {"amount_cents": True},
            {"amount_cents": 2**63}, {"direction": "sideways"}, {"status": "unknown"}, {"currency": "X" * 9},
            {"merchant": None}, {"merchant": "nul\x00byte"}, {"description": 5}, {"description": "nul\x00byte"},
            {"category": "x" * 65}, {"category": ["meals"]}, {"updated_at": None}, {"id": None}, {"id": "x" * 65}, {"id": ""},
            {"id": "nul\x00byte"}, {"id": "\ud800"}, {"merchant": "half an emoji \ud83d"},
        ]
        for change in bad:
            job = self.sync([row(1), row(2, **change), row(3)])
            self.assertEqual((job.state, job.skipped), ("succeeded", 1), change)
            self.assertEqual(Transaction.objects.count(), 2, change)
        job = self.sync([row(1), "not a row", row(3)])
        self.assertEqual((job.state, job.skipped), ("succeeded", 1))

    def test_bad_version_of_a_known_row_keeps_our_copy(self):
        self.sync([row(1, category="travel"), row(2)], logs=False)
        with mock.patch.object(vendor, "get") as get:
            job = self.sync([self.without(1, "amount_cents"), row(2)])
        get.assert_not_called()  # it was in the crawl, so it isn't missing
        self.assertEqual(job.deleted, 0)
        self.assertEqual(Transaction.objects.get(id="txn_000001").category, "travel")

    def test_bad_reply_when_confirming_a_missing_row_keeps_our_copy(self):
        self.sync([row(1), row(2)], logs=False)
        with mock.patch.object(vendor, "get", return_value=self.without(1, "merchant")):
            job = self.sync([row(2)])
        self.assertEqual((job.state, job.skipped, job.deleted), ("succeeded", 1, 0))
        self.assertEqual(Transaction.objects.count(), 2)

    def test_mostly_bad_rows_fail_the_sync(self):
        """That isn't a stray row: Ledgerly changed its format. Say we're out of date."""
        self.sync([row(1)], logs=False)
        job = self.sync([row(1, category="meals"), self.without(2, "status"), self.without(3, "status")], logs=False)
        self.assertEqual(job.state, "failed")
        self.assertIsNone(Transaction.objects.get(id="txn_000001").category)
        self.assertTrue(jobs.status()["stale"])

    def test_status_says_how_many_are_skipped_until_fixed(self):
        self.sync([row(1), self.without(2, "status")])
        self.assertEqual(jobs.status()["skipped"], 1)
        self.sync([row(1), row(2)], logs=False)
        self.assertEqual(jobs.status()["skipped"], 0)
        self.assertEqual(Transaction.objects.count(), 2)
