import json
from unittest import mock

from django.test import TestCase

from transactions import vendor
from transactions.models import Transaction

from .test_sync import row


def vendor_row(**kw):
    return row(4, category=kw.pop("category", None), updated_at="2026-12-17T10:00:00Z", **kw)


class RecategorizeTests(TestCase):
    def setUp(self):
        from transactions.sync import to_model

        to_model(row(4)).save()

    def patch(self, body, txn_id="txn_000004"):
        return self.client.patch(f"/api/transactions/{txn_id}", json.dumps(body), content_type="application/json")

    def test_writes_vendor_then_local_from_response(self):
        with mock.patch.object(vendor, "update", return_value=vendor_row(category="travel")) as u:
            r = self.patch({"category": "travel"})
        self.assertEqual(r.status_code, 200)
        u.assert_called_once_with("txn_000004", {"category": "travel"})  # exactly {"category": ...}
        t = Transaction.objects.get(id="txn_000004")
        self.assertEqual(t.category, "travel")
        self.assertEqual(t.updated_at, "2026-12-17T10:00:00Z")  # vendor's timestamp, not ours
        self.assertEqual(r.json()["category"], "travel")

    def test_malformed_reply_is_502_and_keeps_our_row(self):
        reply = vendor_row(category="travel")
        del reply["amount_cents"]
        with mock.patch.object(vendor, "update", return_value=reply):
            r = self.patch({"category": "travel"})
        self.assertEqual(r.status_code, 502)
        self.assertIsNone(Transaction.objects.get(id="txn_000004").category)

    def test_null_uncategorizes(self):
        Transaction.objects.filter(id="txn_000004").update(category="meals")
        with mock.patch.object(vendor, "update", return_value=vendor_row(category=None)) as u:
            r = self.patch({"category": None})
        self.assertEqual(r.status_code, 200)
        u.assert_called_once_with("txn_000004", {"category": None})
        self.assertIsNone(Transaction.objects.get(id="txn_000004").category)

    def test_unknown_category_is_400_without_vendor_call(self):
        with mock.patch.object(vendor, "update") as u:
            r = self.patch({"category": "nonsense"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["code"], "bad_request")
        u.assert_not_called()

    def test_income_on_debit_is_400_without_vendor_call(self):
        with mock.patch.object(vendor, "update") as u:
            r = self.patch({"category": "income"})  # txn_000004 is a debit
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"]["message"], "Only money coming in can be income.")
        u.assert_not_called()
        self.assertIsNone(Transaction.objects.get(id="txn_000004").category)

    def test_income_on_credit_is_allowed(self):
        from transactions.sync import to_model

        to_model(row(7, direction="credit")).save()
        with mock.patch.object(vendor, "update", return_value=row(7, direction="credit", category="income")) as u:
            r = self.patch({"category": "income"}, txn_id="txn_000007")
        self.assertEqual(r.status_code, 200)
        u.assert_called_once_with("txn_000007", {"category": "income"})

    def test_bad_body_is_400(self):
        with mock.patch.object(vendor, "update") as u:
            for body in ({}, {"category": "meals", "description": "x"}, ["meals"]):
                self.assertEqual(self.patch(body).status_code, 400, body)
        u.assert_not_called()

    def test_same_category_skips_vendor(self):
        with mock.patch.object(vendor, "update") as u:
            r = self.patch({"category": None})
        self.assertEqual(r.status_code, 200)
        u.assert_not_called()

    def test_unknown_id_is_404(self):
        with mock.patch.object(vendor, "update") as u:
            r = self.patch({"category": "meals"}, txn_id="txn_999999")
        self.assertEqual(r.status_code, 404)
        u.assert_not_called()

    def test_vendor_error_is_502_and_row_unchanged(self):
        before = Transaction.objects.get(id="txn_000004").updated_at
        with mock.patch.object(vendor, "update", side_effect=vendor.VendorError(None, "vendor_unavailable", "down")):
            r = self.patch({"category": "travel"})
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.json()["error"]["code"], "vendor_unavailable")
        t = Transaction.objects.get(id="txn_000004")
        self.assertIsNone(t.category)
        self.assertEqual(t.updated_at, before)

    def test_vendor_404_removes_local_row(self):
        with mock.patch.object(vendor, "update", side_effect=vendor.VendorError(404, "not_found", "gone")):
            r = self.patch({"category": "travel"})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(Transaction.objects.filter(id="txn_000004").exists())
