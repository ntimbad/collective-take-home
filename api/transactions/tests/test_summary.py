from django.test import TestCase
from django.utils import timezone

from transactions.models import SyncState, Transaction

from .test_list import SEED


def add(id_, d, amt, direction, cat, status="posted", currency="USD"):
    Transaction.objects.create(
        id=id_, account_id="a", posted_on=d, amount_cents=amt, direction=direction,
        currency=currency, merchant="M", category=cat, description="", status=status, updated_at="x",
    )


class SummaryTests(TestCase):
    def setUp(self):
        for row in SEED:
            add(*row)
        SyncState.objects.create(id=1, last_synced_at=timezone.now(), last_attempt_ok=True)

    def get(self, month):
        return self.client.get("/api/summary", {"month": month} if month is not None else {})

    def test_october_seed(self):
        body = self.get("2026-10").json()
        self.assertEqual(body["spend_cents"], 35874)  # 4599 + 2400 + 31275 - 2400
        self.assertEqual(body["income_cents"], 850000)
        self.assertEqual(body["net_cents"], 814126)
        self.assertEqual(body["pending_spend_cents"], 31275)  # the Delta flight is pending spend
        self.assertEqual(body["pending_income_cents"], 0)
        self.assertEqual(body["uncategorized_cents"], 31275)
        self.assertEqual(body["unclassified_credit_cents"], 0)
        self.assertEqual(
            body["by_category"],
            [
                {"category": None, "spend_cents": 31275},
                {"category": "meals", "spend_cents": 4599},
                {"category": "software", "spend_cents": 0},  # refund fully offsets the seat
            ],
        )
        self.assertFalse(body["stale"])

    def test_refund_bigger_than_spend_goes_negative(self):
        add("r1", "2026-10-02", 10000, "credit", "travel")
        body = self.get("2026-10").json()
        travel = next(g for g in body["by_category"] if g["category"] == "travel")
        self.assertEqual(travel["spend_cents"], -10000)
        self.assertEqual(body["spend_cents"], 35874 - 10000)
        self.assertEqual(body["income_cents"], 850000)

    def test_pending_is_split_by_the_number_it_affects(self):
        add("p1", "2026-10-05", 100000, "credit", "income", status="pending")  # pending client payment
        add("p2", "2026-10-06", 1000, "credit", "travel", status="pending")  # pending refund lowers spend
        add("p3", "2026-10-07", 700, "credit", None, status="pending")  # unclassified: in neither number
        body = self.get("2026-10").json()
        self.assertEqual(body["pending_income_cents"], 100000)
        self.assertEqual(body["pending_spend_cents"], 31275 - 1000)

    def test_null_category_credit_is_not_income(self):
        add("c1", "2026-10-03", 5000, "credit", None)
        body = self.get("2026-10").json()
        self.assertEqual(body["unclassified_credit_cents"], 5000)
        self.assertEqual(body["income_cents"], 850000)
        self.assertEqual(body["spend_cents"], 35874)
        self.assertEqual(body["uncategorized_cents"], 31275)

    def test_month_boundaries(self):
        add("b1", "2026-09-30", 100, "debit", "meals")
        add("b2", "2026-11-01", 100, "debit", "meals")
        add("b3", "2026-10-01", 100, "debit", "meals")
        add("b4", "2026-10-31", 100, "debit", "meals")
        self.assertEqual(self.get("2026-10").json()["spend_cents"], 35874 + 200)

    def test_december_rolls_into_next_year(self):
        add("d1", "2026-12-31", 100, "debit", "meals")
        add("d2", "2027-01-01", 100, "debit", "meals")
        self.assertEqual(self.get("2026-12").json()["spend_cents"], 100)

    def test_empty_month(self):
        body = self.get("2026-11").json()
        for k in ("spend_cents", "income_cents", "net_cents", "pending_spend_cents", "pending_income_cents",
                  "uncategorized_cents", "unclassified_credit_cents"):
            self.assertEqual(body[k], 0, k)
        self.assertEqual(body["by_category"], [])

    def test_non_usd_excluded(self):
        add("e1", "2026-10-05", 9999, "debit", "meals", currency="EUR")
        self.assertEqual(self.get("2026-10").json()["spend_cents"], 35874)

    def test_bad_month(self):
        for m in (None, "", "2026-13", "abc", "2026-1", "2026-10-01"):
            r = self.get(m)
            self.assertEqual(r.status_code, 400, m)
            self.assertEqual(r.json()["error"]["code"], "bad_request")

    def test_months(self):
        add("m1", "2026-08-15", 100, "debit", "meals")
        self.assertEqual(self.client.get("/api/summary/months").json(), {"months": ["2026-10", "2026-08"]})
