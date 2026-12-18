from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import categories, queries, summary, sync, vendor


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
