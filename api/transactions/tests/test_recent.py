"""Recent crawls. ASSUMPTION: a new row's posted_on is the day Ledgerly received it, so new rows always land at
the top of the list. Changes to older rows wait for the nightly full crawl."""

from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from transactions import jobs, sync, vendor, worker
from transactions.models import SyncJob, Transaction
from transactions.tests.test_sync import patch_get, patch_list, row

TODAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=dt_timezone.utc)


def day(n):
    """n days before TODAY, as the contract's string."""
    return (TODAY - timedelta(days=n)).isoformat()


class CrawlStopTests(TestCase):
    def crawl(self, pages, **kw):
        with mock.patch.object(vendor, "_request", side_effect=pages) as self.request:
            return vendor.list_all(**kw)

    def test_stops_after_the_page_that_reaches_the_cutoff(self):
        pages = [
            {"data": [row(1, posted_on=day(0)), row(2, posted_on=day(1))], "next_cursor": "2"},
            {"data": [row(3, posted_on=day(2)), row(4, posted_on=day(3))], "next_cursor": "4"},
            {"data": [row(5, posted_on=day(9))], "next_cursor": None},
        ]
        rows = self.crawl(pages, stop_before=TODAY - timedelta(days=2))
        self.assertEqual([r["id"] for r in rows], ["txn_000001", "txn_000002", "txn_000003", "txn_000004"])
        self.assertEqual(self.request.call_count, 2)

    def test_a_bad_date_on_the_last_row_does_not_stop_early(self):
        pages = [
            {"data": [row(1, posted_on=day(0)), row(2, posted_on="garbage")], "next_cursor": "2"},
            {"data": [row(3, posted_on=day(5))], "next_cursor": "3"},
        ]
        self.crawl(pages, stop_before=TODAY - timedelta(days=2))
        self.assertEqual(self.request.call_count, 2)

    def test_without_a_cutoff_it_crawls_everything(self):
        pages = [{"data": [row(1, posted_on=day(9))], "next_cursor": "1"}, {"data": [], "next_cursor": None}]
        self.crawl(pages)
        self.assertEqual(self.request.call_count, 2)


@mock.patch.object(timezone, "now", lambda: NOW)
class RecentSyncTests(TestCase):
    def setUp(self):
        self.old, self.recent = row(1, posted_on=day(30)), row(2, posted_on=day(1))
        with patch_list([self.recent, self.old]):
            sync.sync_transactions(mode="full")

    def test_old_rows_outside_the_window_are_left_alone(self):
        with patch_list([self.recent]), patch_get() as get:
            result = sync.sync_transactions(mode="recent")
        get.assert_not_called()  # not missing: we just didn't look that far
        self.assertEqual(result["deleted"], 0)
        self.assertTrue(Transaction.objects.filter(id="txn_000001").exists())

    def test_crawl_stops_at_two_days_back(self):
        with patch_list([self.recent]) as crawl:
            sync.sync_transactions(mode="recent")
        self.assertEqual(crawl.call_args.kwargs["stop_before"], TODAY - timedelta(days=2))

    def test_new_and_changed_recent_rows_are_saved(self):
        with patch_list([row(3, posted_on=day(0)), row(2, posted_on=day(1), category="meals")]):
            result = sync.sync_transactions(mode="recent")
        self.assertEqual(result["upserted"], 2)
        self.assertEqual(Transaction.objects.get(id="txn_000002").category, "meals")

    def test_recent_row_deleted_upstream_is_removed(self):
        with patch_list([]), patch_get(exc=vendor.VendorError(404, "not_found", "gone")) as get:
            result = sync.sync_transactions(mode="recent")
        get.assert_called_once_with("txn_000002")
        self.assertEqual(result["deleted"], 1)

    def test_status_shows_when_each_kind_of_sync_last_finished(self):
        full = jobs.status()["last_full_synced_at"]
        self.assertIsNotNone(full)
        with mock.patch.object(timezone, "now", lambda: NOW + timedelta(minutes=5)), patch_list([self.recent]):
            sync.sync_transactions(mode="recent")
        status = jobs.status()
        self.assertEqual(status["last_synced_at"], NOW + timedelta(minutes=5))
        self.assertEqual(status["last_full_synced_at"], full)  # a recent sync doesn't move it

    def test_reads_carry_the_last_full_sync(self):
        self.assertIn("last_full_synced_at", self.client.get("/api/sync/status").json())
        self.assertIn("last_full_synced_at", self.client.get("/api/transactions").json())

    def test_full_crawl_still_finds_old_deletions(self):
        with patch_list([self.recent]), patch_get(exc=vendor.VendorError(404, "not_found", "gone")):
            result = sync.sync_transactions(mode="full")
        self.assertEqual(result["deleted"], 1)
        self.assertFalse(Transaction.objects.filter(id="txn_000001").exists())


@override_settings(NIGHTLY_SYNC_HOUR_UTC=8)
class ModeTests(TestCase):
    def at(self, when):
        return mock.patch.object(timezone, "now", lambda: when)

    def sync_at(self, reason, when=NOW, rows=()):
        with self.at(when):
            job = jobs.enqueue(reason)
            with patch_list(list(rows)):
                worker.run_once()
        job.refresh_from_db()
        return job

    def test_first_sync_is_full(self):
        self.assertEqual(self.sync_at("startup").mode, "full")

    def test_after_a_full_crawl_reads_and_refresh_are_recent(self):
        self.sync_at("startup")
        self.assertEqual(self.sync_at("read", NOW + timedelta(minutes=5)).mode, "recent")
        self.assertEqual(self.sync_at("refresh", NOW + timedelta(minutes=6)).mode, "recent")

    def test_overdue_full_crawl_happens_on_the_next_sync(self):
        """If the nightly one was missed, for example because the worker was down."""
        self.sync_at("startup")
        self.assertEqual(self.sync_at("read", NOW + timedelta(hours=27)).mode, "full")

    def test_nightly_is_due_once_after_the_hour(self):
        self.sync_at("startup", datetime(2026, 12, 21, 7, 0, tzinfo=dt_timezone.utc))
        with self.at(datetime(2026, 12, 21, 7, 59, tzinfo=dt_timezone.utc)):
            self.assertIsNone(jobs.enqueue_nightly_if_due())
        with self.at(datetime(2026, 12, 21, 8, 1, tzinfo=dt_timezone.utc)):
            job = jobs.enqueue_nightly_if_due()
            self.assertEqual((job.reason, job.mode), ("nightly", "full"))
            self.assertEqual(jobs.enqueue_nightly_if_due().id, job.id)  # still the queued one
            with patch_list([]):
                worker.run_once()
            self.assertIsNone(jobs.enqueue_nightly_if_due())  # done for tonight
        with self.at(datetime(2026, 12, 22, 8, 1, tzinfo=dt_timezone.utc)):
            self.assertIsNotNone(jobs.enqueue_nightly_if_due())

    def test_a_queued_recent_job_becomes_full_when_a_full_one_is_asked_for(self):
        self.sync_at("startup")
        with self.at(NOW + timedelta(minutes=5)):
            recent = jobs.enqueue("read")
            self.assertEqual(recent.mode, "recent")
            self.assertEqual(jobs.enqueue("nightly").id, recent.id)
        recent.refresh_from_db()
        self.assertEqual(recent.mode, "full")

    def test_a_failed_full_crawl_retries_as_full(self):
        """Tonight's full crawl fails while yesterday's is still under 26 hours old. The retry must not be recent."""
        self.sync_at("startup", datetime(2026, 12, 20, 8, 1, tzinfo=dt_timezone.utc))
        with self.at(datetime(2026, 12, 21, 8, 1, tzinfo=dt_timezone.utc)):
            jobs.enqueue_nightly_if_due()
            with mock.patch.object(vendor, "list_all", side_effect=vendor.VendorError(503, "unavailable", "down")):
                worker.run_once()
            retry = SyncJob.objects.get(state="queued")
        self.assertEqual((retry.reason, retry.mode), ("retry", "full"))

    def test_mode_is_in_the_job_response(self):
        r = self.client.post("/api/sync")
        self.assertEqual(r.json()["mode"], "full")

    def test_post_sync_can_ask_for_a_full_crawl(self):
        """For backfills, like the seed script's backdated history, which the assumption doesn't cover."""
        self.sync_at("startup")
        with self.at(NOW + timedelta(minutes=5)):
            self.assertEqual(self.client.post("/api/sync").json()["mode"], "recent")
            self.assertEqual(self.client.post("/api/sync?mode=full").json()["mode"], "full")
            self.assertEqual(self.client.post("/api/sync?mode=sideways").status_code, 400)
