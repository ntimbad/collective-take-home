"""vendor.py against a real local HTTP server.
Sync tests mock vendor.get, so these are what prove a real 404 means `not_found`,
and that a crawl reuses one connection."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from django.test import SimpleTestCase, override_settings

from transactions import vendor


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # the timeout test hangs up before the reply is written


class FakeVendor:
    """Serves `routes` ({path: (status, body)}) over HTTP/1.1 keep-alive and counts TCP connections."""

    def __init__(self, routes: dict, delay: float = 0):
        self.routes, self.delay, self.connections = routes, delay, 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                fake.connections += 1
                super().setup()

            def do_GET(self):
                time.sleep(fake.delay)
                status, body = fake.routes.get(self.path, (404, {"error": {"code": "not_found", "message": "no"}}))
                payload = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = QuietServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.settings = override_settings(VENDOR_URL=self.url)
        self.settings.enable()
        return self

    def __exit__(self, *exc):
        self.settings.disable()
        self.server.shutdown()
        self.server.server_close()


def row(i):
    return {"id": f"txn_{i:06d}"}


class VendorErrorMappingTests(SimpleTestCase):
    def test_404_is_not_found(self):
        body = {"error": {"code": "not_found", "message": "Transaction txn_000099 not found."}}
        with FakeVendor({"/v1/transactions/txn_000099": (404, body)}):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000099")
        self.assertTrue(ctx.exception.not_found)
        self.assertEqual(ctx.exception.code, "not_found")

    def test_500_is_not_not_found(self):
        with FakeVendor({"/v1/transactions/txn_000001": (500, b"Internal Server Error")}):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000001")
        self.assertFalse(ctx.exception.not_found)
        self.assertEqual(ctx.exception.status, 500)
        self.assertEqual(ctx.exception.code, "vendor_error")

    def test_unreachable_is_not_not_found(self):
        with socket.socket() as s:  # grab a free port, then close it so nothing listens there
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with override_settings(VENDOR_URL=f"http://127.0.0.1:{port}"):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000001")
        self.assertFalse(ctx.exception.not_found)
        self.assertEqual(ctx.exception.code, "vendor_unavailable")

    def test_timeout_is_not_not_found(self):
        with FakeVendor({"/v1/transactions/txn_000001": (200, row(1))}, delay=0.5), mock.patch.object(vendor, "TIMEOUT", 0.1):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.get("txn_000001")
        self.assertFalse(ctx.exception.not_found)
        self.assertEqual(ctx.exception.code, "vendor_unavailable")


class CrawlTests(SimpleTestCase):
    def test_crawl_follows_cursor_over_one_connection(self):
        routes = {
            "/v1/transactions?limit=100": (200, {"data": [row(1), row(2)], "next_cursor": "2"}),
            "/v1/transactions?limit=100&cursor=2": (200, {"data": [row(3)], "next_cursor": "3"}),
            "/v1/transactions?limit=100&cursor=3": (200, {"data": [row(4)], "next_cursor": None}),
        }
        with FakeVendor(routes) as fake:
            rows = vendor.list_all()
        self.assertEqual([r["id"] for r in rows], ["txn_000001", "txn_000002", "txn_000003", "txn_000004"])
        self.assertEqual(fake.connections, 1)

    def test_crawl_fails_whole_when_a_page_fails(self):
        routes = {
            "/v1/transactions?limit=100": (200, {"data": [row(1)], "next_cursor": "1"}),
            "/v1/transactions?limit=100&cursor=1": (500, b"boom"),
        }
        with FakeVendor(routes), mock.patch.object(vendor, "sleep"):
            with self.assertRaises(vendor.VendorError) as ctx:
                vendor.list_all()
        self.assertEqual(ctx.exception.status, 500)


class RetryTests(SimpleTestCase):
    """The crawl retries a page, so one blip doesn't waste the pages before it."""

    def crawl(self, responses, **kw):
        with mock.patch.object(vendor, "_request", side_effect=responses) as self.request, \
                mock.patch.object(vendor, "sleep") as self.sleep:
            return vendor.list_all(**kw)

    def error(self, status):
        return vendor.VendorError(status, "x", "x")

    def test_page_retried_then_succeeds(self):
        for status in (None, 429, 503):
            pages = [
                {"data": [row(1)], "next_cursor": "1"},
                self.error(status), self.error(status),
                {"data": [row(2)], "next_cursor": None},
            ]
            self.assertEqual(self.crawl(pages), [row(1), row(2)], status)
            self.assertEqual(self.sleep.call_count, 2)

    def test_page_gives_up_after_3_retries(self):
        with self.assertRaises(vendor.VendorError):
            self.crawl([self.error(503)] * 10)
        self.assertEqual(self.request.call_count, 4)
        for call, longest in zip(self.sleep.call_args_list, (0.5, 1, 2), strict=True):
            self.assertTrue(0 <= call.args[0] <= longest)

    def test_400_is_not_retried(self):
        with self.assertRaises(vendor.VendorError):
            self.crawl([self.error(400)] * 10)
        self.assertEqual(self.request.call_count, 1)

    def test_on_page_counts_pages(self):
        seen = []
        self.crawl([{"data": [], "next_cursor": c} for c in ("1", "2", None)], on_page=seen.append)
        self.assertEqual(seen, [1, 2, 3])
