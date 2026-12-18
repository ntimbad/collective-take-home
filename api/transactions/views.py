from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import categories, queries, sync, vendor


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


@api_view(["GET"])
def transactions_view(request):
    status = sync.ensure_fresh()
    if status["last_synced_at"] is None:
        # Never synced and the vendor is unreachable: say so, rather than showing "no transactions".
        return error_response(503, "vendor_unavailable", "Couldn't load your transactions yet. Try again shortly.")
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
