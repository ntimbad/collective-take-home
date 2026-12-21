import logging
import signal
from threading import Event

from django.core.management.base import BaseCommand
from django.db import InterfaceError, OperationalError, connection

from transactions import jobs, worker

POLL_SECONDS = 1


class Command(BaseCommand):
    help = "Run queued syncs until told to stop. Safe to run several at once."

    def handle(self, *args, **options):
        logging.basicConfig(level=logging.INFO, format="[worker] %(message)s")
        # On SIGTERM, finish the current job, then exit. If we're killed first, the job's lease expires.
        stop = Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        logging.info("waiting for jobs")
        while not stop.is_set():
            try:
                jobs.enqueue_nightly_if_due()
                ran = worker.run_once()
            except (OperationalError, InterfaceError) as e:
                logging.warning("database unavailable, trying again: %s", e)
                connection.close()
                ran = None
            if ran is None:
                stop.wait(POLL_SECONDS)
