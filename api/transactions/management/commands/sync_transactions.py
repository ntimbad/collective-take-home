import time

from django.core.management.base import BaseCommand

from transactions import jobs, worker

WAIT_SECONDS = 30


class Command(BaseCommand):
    help = "Sync once before the web server starts, so the first page has data. Exits 0 even if Ledgerly is down."

    def handle(self, *args, **options):
        job = jobs.enqueue("startup")
        done = worker.run_once()
        if done:
            self.stdout.write(f"sync {done.state} {done.error}")
            return
        # A worker got the job first. Only wait for it if there's nothing to show yet.
        deadline = time.monotonic() + WAIT_SECONDS
        while jobs.status()["last_synced_at"] is None and time.monotonic() < deadline:
            job.refresh_from_db()
            if job.state in ("succeeded", "failed"):
                break
            time.sleep(0.5)
        self.stdout.write("sync left to the worker")
