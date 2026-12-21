from django.db.models import Count, Sum
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import categories, jobs, queries, recategorize, suggest, summary, vendor
from .models import SyncJob, Transaction


def error_response(status: int, code: str, message: str) -> Response:
    return Response({"error": {"code": code, "message": message}}, status=status)


JOB_FIELDS = [
    "id", "state", "reason", "mode", "error", "pages", "seen", "upserted", "deleted", "skipped", "created_at", "started_at", "finished_at",
]


def job_response(job: SyncJob, status: int = 200) -> Response:
    return Response({f: getattr(job, f) for f in JOB_FIELDS}, status=status)


@api_view(["POST"])
def sync_view(request):
    """Ask for a sync. The worker runs it: poll the job to see how it went. `?mode=full` asks for a full crawl,
    for backfills of older rows, which a recent crawl doesn't look at."""
    mode = request.query_params.get("mode", "recent")
    if mode not in ("recent", "full"):
        return error_response(400, "bad_request", "mode must be recent or full.")
    return job_response(jobs.enqueue("refresh", full=mode == "full"), status=202)


@api_view(["GET"])
def sync_job_view(request, job_id):
    job = SyncJob.objects.filter(id=job_id).first()
    if job is None:
        return error_response(404, "not_found", f"Sync job {job_id} not found.")
    return job_response(job)


@api_view(["GET"])
def sync_status_view(request):
    return Response(jobs.status())


@api_view(["GET"])
def categories_view(request):
    return Response({"categories": categories.CATEGORIES})


NEVER_SYNCED = (503, "vendor_unavailable", "Couldn't load your transactions yet. Try again shortly.")


@api_view(["GET"])
def transactions_view(request):
    status = jobs.request_sync_if_old()
    if status["last_synced_at"] is None:
        # Never synced and the vendor is unreachable: say so, rather than showing "no transactions".
        return error_response(*NEVER_SYNCED)
    try:
        rows, next_cursor = queries.page(request.query_params)
    except queries.BadRequest as e:
        return error_response(400, "bad_request", str(e))
    return Response(
        {
            "results": [queries.serialize(t) for t in rows],
            "next_cursor": next_cursor,
            **status,
        }
    )


@api_view(["GET"])
def summary_view(request):
    status = jobs.request_sync_if_old()
    if status["last_synced_at"] is None:
        return error_response(*NEVER_SYNCED)
    try:
        result = summary.summarize(request.query_params.get("month"))
    except queries.BadRequest as e:
        return error_response(400, "bad_request", str(e))
    return Response({**result, **status})


@api_view(["GET"])
def summary_months_view(request):
    return Response({"months": summary.months_with_data()})


@api_view(["PATCH"])
def transaction_detail_view(request, txn_id):
    body = request.data
    if not isinstance(body, dict) or set(body) != {"category"}:
        return error_response(400, "bad_request", 'Body must be {"category": string | null}.')
    try:
        txn = recategorize.recategorize(txn_id, body["category"])
    except ValueError as e:
        return error_response(400, "bad_request", str(e))
    except recategorize.NotFound:
        return error_response(404, "not_found", f"Transaction {txn_id} not found.")
    except vendor.VendorError as e:
        # e.message is technical (urllib errors); the code carries the detail, the message is for the member.
        return error_response(502, e.code, "Ledgerly didn't save the change. Try again in a moment.")
    return Response(queries.serialize(txn))


def inbox_size() -> dict:
    agg = Transaction.objects.filter(category__isnull=True).aggregate(count=Count("id"), total=Sum("amount_cents"))
    return {"count": agg["count"], "total_cents": agg["total"] or 0}


@api_view(["GET"])
def review_view(request):
    """One page of transactions with no category, each with a suggestion the member can accept.
    `count` and `total_cents` cover all of them, not just this page."""
    status = jobs.request_sync_if_old()
    if status["last_synced_at"] is None:
        return error_response(*NEVER_SYNCED)
    paging = {k: request.query_params.get(k) for k in ("limit", "cursor")}
    try:
        rows, next_cursor = queries.page({"category": queries.UNCATEGORIZED, **paging})
    except queries.BadRequest as e:
        return error_response(400, "bad_request", str(e))
    history = suggest.build_history()
    return Response(
        {
            "results": [{**queries.serialize(t), "suggestion": suggest.suggest(t, history)} for t in rows],
            "next_cursor": next_cursor,
            **inbox_size(),
            **status,
        }
    )


@api_view(["GET"])
def review_count_view(request):
    """Just the inbox size, for the nav badge. No suggestions, so it stays cheap on every page load."""
    return Response(inbox_size())
