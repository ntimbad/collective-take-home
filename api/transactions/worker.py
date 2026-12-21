"""Runs queued syncs. `manage.py sync_worker` calls run_once in a loop."""

import logging

from . import jobs, sync, vendor
from .models import SyncJob

log = logging.getLogger(__name__)


def run_once() -> SyncJob | None:
    """Run the due job, if there is one. A failed sync is recorded on the job, never raised."""
    job = jobs.claim()
    if job is None:
        return None
    try:
        try:
            sync.sync_transactions(job)
        except jobs.LeaseLost:
            raise
        except vendor.VendorError as e:
            jobs.fail(job, e.message)
        except Exception as e:  # e.g. a page with no `data`: the member still has our last good copy
            log.exception("sync job %s crashed", job.id)
            jobs.fail(job, f"{type(e).__name__}: {e}")
    except jobs.LeaseLost:
        log.warning("sync job %s lost its lease, nothing saved", job.id)
    job.refresh_from_db()
    log.info("sync job %s %s %s: pages=%s seen=%s upserted=%s deleted=%s skipped=%s %s",
             job.id, job.mode, job.state, job.pages, job.seen, job.upserted, job.deleted, job.skipped, job.error)
    return job
