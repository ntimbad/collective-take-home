from django.db.models import Count, Sum
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import categories, queries, recategorize, suggest, summary, sync, vendor
from .models import Transaction


def error_response(status: int, code: str, message: str) -> Response:
    return Response({"error": {"code": code, "message": message}}, status=status)


@api_view(["POST"])
def sync_view(request):
    try:
        result = sync.sync_transactions()
    except vendor.VendorError as e:
        return error_response(502, e.code, e.message)
    return Response({**result, **sync.sync_status()})


@api_view(["GET"])
def categories_view(request):
    return Response({"categories": categories.CATEGORIES})


NEVER_SYNCED = (503, "vendor_unavailable", "Couldn't load your transactions yet. Try again shortly.")


@api_view(["GET"])
def transactions_view(request):
    status = sync.ensure_fresh()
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
    status = sync.ensure_fresh()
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


@api_view(["GET"])
def review_view(request):
    """Everything with no category, each with a suggestion the member can accept."""
    status = sync.ensure_fresh()
    if status["last_synced_at"] is None:
        return error_response(*NEVER_SYNCED)
    rows = list(Transaction.objects.filter(category__isnull=True).order_by("-posted_on", "-id"))
    history = suggest.build_history()
    return Response(
        {
            "results": [{**queries.serialize(t), "suggestion": suggest.suggest(t, history)} for t in rows],
            "count": len(rows),
            "total_cents": sum(t.amount_cents for t in rows),
            **status,
        }
    )


@api_view(["GET"])
def review_count_view(request):
    """Just the inbox size, for the nav badge. No suggestions, so it stays cheap on every page load."""
    agg = Transaction.objects.filter(category__isnull=True).aggregate(count=Count("id"), total=Sum("amount_cents"))
    return Response({"count": agg["count"], "total_cents": agg["total"] or 0})
