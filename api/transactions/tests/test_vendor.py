"""vendor.py turns HTTP responses into VendorError correctly.
Sync tests mock vendor.get, so these are what prove a real 404 means `not_found`."""

import io
import urllib.error
from unittest import mock

from django.test import SimpleTestCase

from transactions import vendor


def http_error(status, body: bytes):
    return urllib.error.HTTPError("http://vendor", status, "err", {}, io.BytesIO(body))


def patch_urlopen(exc):
    return mock.patch("urllib.request.urlopen", side_effect=exc)


class VendorErrorMappingTests(SimpleTestCase):
    def test_404_is_not_found(self):
        body = b'{"error": {"code": "not_found", "message": "Transaction txn_000099 not found."}}'
        with patch_urlopen(http_error(404, body)):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000099")
        self.assertTrue(ctx.exception.not_found)
        self.assertEqual(ctx.exception.code, "not_found")

    def test_500_is_not_not_found(self):
        with patch_urlopen(http_error(500, b"Internal Server Error")):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000001")
        self.assertFalse(ctx.exception.not_found)
        self.assertEqual(ctx.exception.status, 500)

    def test_unreachable_is_not_not_found(self):
        with patch_urlopen(urllib.error.URLError("Name or service not known")):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000001")
        self.assertFalse(ctx.exception.not_found)
        self.assertEqual(ctx.exception.code, "vendor_unavailable")

    def test_timeout_is_not_not_found(self):
        with patch_urlopen(TimeoutError()):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000001")
        self.assertFalse(ctx.exception.not_found)
