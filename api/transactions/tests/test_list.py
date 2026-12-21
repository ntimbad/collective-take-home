from django.db import connection
from django.test import TestCase

from transactions import queries
from transactions.models import SyncState, Transaction
from django.utils import timezone

SEED = [
    ("txn_000001", "2026-10-28", 4599, "debit", "meals", "posted"),
    ("txn_000002", "2026-10-25", 850000, "credit", "income", "posted"),
    ("txn_000003", "2026-10-21", 2400, "debit", "software", "posted"),
    ("txn_000004", "2026-10-14", 31275, "debit", None, "pending"),
    ("txn_000005", "2026-10-14", 2400, "credit", "software", "posted"),
]


def ids(resp):
    return [r["id"] for r in resp.json()["results"]]


class ListTests(TestCase):
    def setUp(self):
        for id_, d, amt, direction, cat, st in SEED:
            Transaction.objects.create(
                id=id_, account_id="a", posted_on=d, amount_cents=amt, direction=direction,
                currency="USD", merchant="M", category=cat, description="", status=st, updated_at="x",
            )
        SyncState.objects.create(id=1, last_synced_at=timezone.now(), last_attempt_ok=True)

    def get(self, **params):
        return self.client.get("/api/transactions", params)

    def test_no_params_order(self):
        r = self.get()
        # same-day rows: id desc tiebreak puts 000005 before 000004
        self.assertEqual(ids(r), ["txn_000001", "txn_000002", "txn_000003", "txn_000005", "txn_000004"])
        body = r.json()
        self.assertIsNone(body["next_cursor"])
        self.assertFalse(body["stale"])

    def test_category_filter(self):
        self.assertEqual(ids(self.get(category="software")), ["txn_000003", "txn_000005"])

    def test_uncategorized_filter(self):
        self.assertEqual(ids(self.get(category="uncategorized")), ["txn_000004"])

    def test_unknown_category_400(self):
        r = self.get(category="nonsense")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "bad_request")

    def test_inclusive_date_range(self):
        self.assertEqual(
            ids(self.get(**{"from": "2026-10-14", "to": "2026-10-21"})),
            ["txn_000003", "txn_000005", "txn_000004"],
        )
        self.assertEqual(ids(self.get(**{"from": "2026-10-21", "to": "2026-10-21"})), ["txn_000003"])

    def test_combined_filters(self):
        self.assertEqual(ids(self.get(category="software", **{"from": "2026-10-15"})), ["txn_000003"])

    def test_bad_params(self):
        for params in [{"from": "bad"}, {"to": "2026-13-01"}, {"from": "2026-10-20", "to": "2026-10-01"},
                       {"status": "x"}, {"limit": "0"}, {"limit": "abc"}, {"limit": "101"}, {"cursor": "!!"}]:
            r = self.get(**params)
            self.assertEqual(r.status_code, 400, params)
            self.assertEqual(r.json()["error"]["code"], "bad_request")

    def test_status_filter(self):
        self.assertEqual(ids(self.get(status="pending")), ["txn_000004"])

    def test_signed_amount(self):
        rows = {r["id"]: r for r in self.get().json()["results"]}
        self.assertEqual(rows["txn_000001"]["signed_amount_cents"], -4599)
        self.assertEqual(rows["txn_000005"]["signed_amount_cents"], 2400)

    def test_pagination_no_overlap_no_gaps(self):
        seen, cursor = [], None
        for _ in range(10):
            params = {"limit": 2}
            if cursor:
                params["cursor"] = cursor
            body = self.get(**params).json()
            seen += [r["id"] for r in body["results"]]
            cursor = body["next_cursor"]
            if not cursor:
                break
        self.assertEqual(seen, ["txn_000001", "txn_000002", "txn_000003", "txn_000005", "txn_000004"])

    def test_pagination_with_filter(self):
        body = self.get(category="software", limit=1).json()
        self.assertEqual([r["id"] for r in body["results"]], ["txn_000003"])
        body = self.get(category="software", limit=1, cursor=body["next_cursor"]).json()
        self.assertEqual([r["id"] for r in body["results"]], ["txn_000005"])
        self.assertIsNone(body["next_cursor"])

    def test_cursor_page_starts_at_the_cursor_in_the_index(self):
        """Without a bound Postgres can seek to, a deep page walks the index from the newest row."""
        cursor = queries.encode_cursor(Transaction.objects.get(id="txn_000003"))
        with connection.cursor() as c:
            c.execute("SET LOCAL enable_seqscan = off")  # with 5 rows it would never pick the index
            c.execute("SET LOCAL enable_bitmapscan = off")
        plan = queries.filter_transactions({"cursor": cursor}).explain()
        self.assertRegex(plan, r"Index Cond: \(posted_on <= '2026-10-21'::date\)")

    def test_filter_function_directly(self):
        self.assertEqual(queries.filter_transactions({"category": "uncategorized"}).count(), 1)
        with self.assertRaises(queries.BadRequest):
            queries.filter_transactions({"from": "nope"})
