from django.db import connection
from rest_framework.decorators import api_view
from rest_framework.response import Response

from transactions import vendor


@api_view(["GET"])
def ping(request):
    with connection.cursor() as cur:
        cur.execute("SELECT 1")
    try:
        vendor_status = vendor.health()
    except vendor.VendorError as e:
        vendor_status = e.code
    return Response({"db": "ok", "vendor": vendor_status})
