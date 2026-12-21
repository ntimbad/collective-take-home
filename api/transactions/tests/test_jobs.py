from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from transactions import jobs
from transactions.models import SyncJob, SyncState

RESULT = {"seen": 0, "upserted": 0, "deleted": 0}


def ago(**kw):
    return timezone.now() - timedelta(**kw)


def synced(when, ok=True):
    SyncState.objects.update_or_create(id=1, defaults={"last_synced_at": when, "last_attempt_ok": ok})


class QueueTests(TestCase):
    def assertDueIn(self, job, seconds):
        self.assertAlmostEqual((job.run_at - timezone.now()).total_seconds(), seconds, delta=2)

    def queued(self):
        return SyncJob.objects.get(state="queued")

    def test_100_reads_add_one_job(self):
        synced(ago(minutes=5))
        for _ in range(100):
            jobs.request_sync_if_old()
        self.assertEqual([j.reason for j in SyncJob.objects.all()], ["read"])

    def test_fresh_copy_adds_nothing(self):
        synced(ago(seconds=10))
        jobs.request_sync_if_old()
        self.assertFalse(SyncJob.objects.exists())

    def test_read_adds_nothing_while_a_job_runs(self):
        synced(ago(minutes=5))
        jobs.request_sync_if_old()
        self.assertIsNotNone(jobs.claim())
        jobs.request_sync_if_old()
        self.assertEqual(SyncJob.objects.count(), 1)

    def test_refresh_during_a_run_queues_the_next(self):
        jobs.enqueue("read")
        running = jobs.claim()
        following = jobs.enqueue("refresh")
        self.assertNotEqual(following.id, running.id)
        self.assertEqual(following.state, "queued")
        self.assertIsNone(jobs.claim())  # one at a time
        jobs.succeed(running, RESULT)
        self.assertEqual(jobs.claim().id, following.id)

    def test_refresh_moves_a_waiting_retry_to_now(self):
        waiting = jobs.enqueue("retry", timedelta(minutes=10))
        self.assertIsNone(jobs.claim())
        self.assertEqual(jobs.enqueue("refresh").id, waiting.id)
        self.assertEqual(jobs.claim().id, waiting.id)

    def test_read_does_not_hurry_a_waiting_retry(self):
        synced(ago(minutes=5), ok=False)
        jobs.enqueue("retry", timedelta(minutes=10))
        jobs.request_sync_if_old()
        self.assertDueIn(self.queued(), 600)

    def test_claim_locks_out_a_second_worker(self):
        jobs.enqueue("read")
        job = jobs.claim()
        self.assertEqual(job.state, "running")
        self.assertIsNone(jobs.claim())

    def test_expired_lease_is_failed_and_retried(self):
        jobs.enqueue("read")
        dead = jobs.claim()
        SyncJob.objects.filter(id=dead.id).update(lease_expires_at=ago(seconds=1))
        retry = jobs.claim()
        self.assertNotEqual(retry.id, dead.id)
        self.assertEqual(retry.reason, "retry")
        dead.refresh_from_db()
        self.assertEqual(dead.state, "failed")
        self.assertIsNotNone(dead.finished_at)

    def test_heartbeat_renews_and_records_progress(self):
        jobs.enqueue("read")
        job = jobs.claim()
        SyncJob.objects.filter(id=job.id).update(lease_expires_at=ago(seconds=1))
        jobs.heartbeat(job, pages=3)
        job.refresh_from_db()
        self.assertEqual(job.pages, 3)
        self.assertGreater(job.lease_expires_at, timezone.now() + timedelta(seconds=50))

    def test_heartbeat_succeed_and_fail_respect_a_lost_lease(self):
        jobs.enqueue("read")
        job = jobs.claim()
        SyncJob.objects.filter(id=job.id).update(state="failed", error="lease expired")
        with self.assertRaises(jobs.LeaseLost):
            jobs.heartbeat(job)
        with self.assertRaises(jobs.LeaseLost):
            jobs.succeed(job, RESULT)
        with self.assertRaises(jobs.LeaseLost):
            jobs.fail(job, "late")
        self.assertFalse(SyncJob.objects.filter(state="queued").exists())

    def test_retry_delay(self):
        seconds = [jobs.retry_delay(n).total_seconds() for n in (1, 2, 3, 6, 50, 5000)]
        self.assertEqual(seconds, [30, 60, 120, 600, 600, 600])

    def run_next(self, ok):
        SyncJob.objects.filter(state="queued").update(run_at=timezone.now())
        jobs.enqueue("read")
        job = jobs.claim()
        jobs.succeed(job, RESULT) if ok else jobs.fail(job, "down")

    def test_fail_queues_retry_with_growing_wait(self):
        self.run_next(ok=False)
        self.assertDueIn(self.queued(), 30)
        self.run_next(ok=False)
        self.assertDueIn(self.queued(), 60)

    def test_success_resets_the_wait(self):
        for ok in (False, False, True, False):
            self.run_next(ok)
        self.assertDueIn(self.queued(), 30)

    def test_fail_keeps_a_refresh_queued_during_the_run(self):
        jobs.enqueue("read")
        job = jobs.claim()
        refresh = jobs.enqueue("refresh")
        jobs.fail(job, "down")
        self.assertEqual(self.queued().id, refresh.id)
        self.assertDueIn(self.queued(), 0)

    def test_refresh_clicks_do_not_lengthen_the_wait(self):
        for _ in range(6):
            jobs.enqueue("refresh")
            jobs.fail(jobs.claim(), "down")
        self.assertDueIn(self.queued(), 30)

    def test_old_history_is_deleted(self):
        for days in (8, 6):
            SyncJob.objects.create(state="succeeded", reason="read", run_at=ago(days=days), finished_at=ago(days=days))
        self.run_next(ok=True)
        ages = sorted((timezone.now() - j.finished_at).days for j in SyncJob.objects.all())
        self.assertEqual(ages, [0, 6])


class StatusTests(TestCase):
    def test_never_synced_is_stale(self):
        self.assertEqual(
            jobs.status(),
            {"last_synced_at": None, "last_full_synced_at": None, "stale": True, "syncing": False,
             "data_version": 0, "skipped": 0},
        )

    def test_old_copy_alone_is_not_stale(self):
        """The first visit after a quiet night: old, but nothing is wrong."""
        synced(ago(hours=12))
        status = jobs.request_sync_if_old()
        self.assertFalse(status["stale"])
        self.assertTrue(status["syncing"])

    def test_unclaimed_due_job_is_stale(self):
        synced(ago(minutes=5))
        jobs.enqueue("read")
        SyncJob.objects.update(run_at=ago(seconds=61))
        self.assertTrue(jobs.status()["stale"])

    def test_queued_job_behind_a_live_run_is_not_stale(self):
        synced(ago(minutes=5))
        jobs.enqueue("read")
        jobs.claim()
        jobs.enqueue("refresh")
        SyncJob.objects.filter(state="queued").update(run_at=ago(seconds=61))
        self.assertFalse(jobs.status()["stale"])

    def test_queued_job_is_not_stale_just_after_a_long_run(self):
        synced(ago(seconds=1))
        SyncJob.objects.create(state="succeeded", reason="read", run_at=ago(minutes=3), finished_at=ago(seconds=1))
        SyncJob.objects.create(state="queued", reason="refresh", run_at=ago(minutes=2))
        self.assertFalse(jobs.status()["stale"])

    def test_reads_jobs_before_the_version(self):
        """The other way round, a sync that commits in between looks finished with nothing new."""
        with CaptureQueriesContext(connection) as queries:
            jobs.status()
        self.assertIn("transactions_syncjob", queries[0]["sql"])
        self.assertIn("transactions_syncstate", queries[-1]["sql"])

    def test_dead_running_job_is_stale(self):
        synced(ago(minutes=5))
        jobs.enqueue("read")
        jobs.claim()
        SyncJob.objects.update(lease_expires_at=ago(seconds=61))
        self.assertTrue(jobs.status()["stale"])

    def test_waiting_retry_is_not_syncing(self):
        synced(ago(minutes=5))
        jobs.enqueue("read")
        jobs.fail(jobs.claim(), "down")
        status = jobs.status()
        self.assertFalse(status["syncing"])
        self.assertTrue(status["stale"])


class ConcurrencyTests(TransactionTestCase):
    """Real threads on separate connections, so the database is what keeps them apart."""

    def at_once(self, fn, n=8):
        barrier = Barrier(n)

        def run(_):
            try:
                barrier.wait()
                return fn()
            finally:
                connection.close()

        with ThreadPoolExecutor(n) as pool:
            return list(pool.map(run, range(n)))

    def test_one_of_many_workers_claims_the_job(self):
        for _ in range(20):
            jobs.enqueue("read")
            claimed = [j for j in self.at_once(jobs.claim) if j]
            self.assertEqual(len(claimed), 1)
            jobs.succeed(claimed[0], RESULT)

    def test_many_requests_share_one_queued_job(self):
        for _ in range(20):
            ids = {j.id for j in self.at_once(lambda: jobs.enqueue("read"))}
            self.assertEqual(len(ids), 1)
            SyncJob.objects.all().delete()

    def test_many_workers_expire_a_dead_job_once(self):
        for _ in range(20):
            jobs.enqueue("read")
            dead = jobs.claim()
            SyncJob.objects.update(lease_expires_at=ago(seconds=1))
            claimed = [j for j in self.at_once(jobs.claim) if j]
            self.assertLessEqual(len(claimed), 1)
            self.assertEqual(SyncJob.objects.exclude(id=dead.id).count(), 1)  # one retry
            SyncJob.objects.all().delete()
