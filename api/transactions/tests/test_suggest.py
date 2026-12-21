from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from transactions import vendor
from transactions.models import SyncState, Transaction
from transactions.suggest import normalize, suggest

from .test_list import SEED


def add(id_, merchant, category=None, updated_at="2026-10-01T00:00:00Z", direction="debit", posted_on="2026-10-01"):
    return Transaction.objects.create(
        id=id_, account_id="a", posted_on=posted_on, amount_cents=1000, direction=direction, currency="USD",
        merchant=merchant, category=category, description="", status="posted", updated_at=updated_at,
    )


class FakeLLM:
    def __init__(self, answer=None, exc=None):
        self.answer, self.exc, self.calls = answer, exc, 0

    def classify(self, merchant, description, amount_cents, direction):
        self.calls += 1
        if self.exc:
            raise self.exc
        return self.answer


class NormalizeTests(TestCase):
    def test_case_punctuation_suffix_spaces(self):
        self.assertEqual(normalize("  Blue Bottle Coffee, Inc. "), normalize("BLUE BOTTLE COFFEE"))
        self.assertEqual(normalize("Acme Studio LLC"), "acme studio")
        self.assertEqual(normalize("Delta   Air Lines"), "delta air lines")


class SuggestTests(TestCase):
    def test_history_beats_rules(self):
        add("h1", "Figma", "office")
        s = suggest(add("t", "FIGMA, Inc."))
        self.assertEqual((s["category"], s["source"]), ("office", "history"))
        self.assertEqual(s["reason"], "You categorized FIGMA, Inc. as office once")

    def test_history_most_common_wins(self):
        add("h1", "Uber", "meals")
        add("h2", "Uber", "travel")
        add("h3", "Uber", "travel")
        s = suggest(add("t", "Uber"))
        self.assertEqual(s["category"], "travel")
        self.assertIn("2 times", s["reason"])

    def test_history_tie_goes_to_most_recent(self):
        add("h1", "Café X", "office", updated_at="2026-10-05T00:00:00Z")
        add("h2", "Café X", "meals", updated_at="2026-10-09T00:00:00Z")
        self.assertEqual(suggest(add("t", "Café X"))["category"], "meals")

    def test_rule_for_known_merchant(self):
        s = suggest(add("t", "Delta Air Lines"))
        self.assertEqual((s["category"], s["source"], s["reason"]), ("travel", "rule", "Known merchant"))

    def test_rule_needs_whole_word_prefix(self):
        self.assertIsNone(suggest(add("t", "Deltaville Hardware")))

    def test_never_suggests_income_for_a_debit(self):
        add("h1", "Delta Air Lines", "income", direction="credit")  # e.g. a refund someone marked income
        s = suggest(add("t", "Delta Air Lines"))  # debit: history says income, so fall through to rules
        self.assertEqual((s["category"], s["source"]), ("travel", "rule"))
        self.assertEqual(suggest(add("c", "Delta Air Lines", direction="credit"))["category"], "income")

    @override_settings(SUGGEST_LLM_ENABLED=True)
    def test_llm_income_for_debit_is_dropped(self):
        self.assertIsNone(suggest(add("t", "Some Corner Shop"), llm=FakeLLM("income")))

    def test_nothing_known_is_none_not_other(self):
        self.assertIsNone(suggest(add("t", "Some Corner Shop")))


class LLMTierTests(TestCase):
    def setUp(self):
        self.txn = add("t", "Some Corner Shop")

    def test_flag_off_never_calls_client(self):
        llm = FakeLLM("office")
        with override_settings(SUGGEST_LLM_ENABLED=False):
            self.assertIsNone(suggest(self.txn, llm=llm))
        self.assertEqual(llm.calls, 0)

    @override_settings(SUGGEST_LLM_ENABLED=True)
    def test_valid_answer(self):
        s = suggest(self.txn, llm=FakeLLM("office"))
        self.assertEqual((s["category"], s["source"]), ("office", "llm"))

    @override_settings(SUGGEST_LLM_ENABLED=True)
    def test_invalid_answer_is_none(self):
        self.assertIsNone(suggest(self.txn, llm=FakeLLM("groceries")))
        self.assertIsNone(suggest(self.txn, llm=FakeLLM(None)))

    @override_settings(SUGGEST_LLM_ENABLED=True)
    def test_error_is_none(self):
        self.assertIsNone(suggest(self.txn, llm=FakeLLM(exc=TimeoutError())))

    @override_settings(SUGGEST_LLM_ENABLED=True)
    def test_not_called_when_rule_answers(self):
        llm = FakeLLM("office")
        self.assertEqual(suggest(add("d", "Delta"), llm=llm)["source"], "rule")
        self.assertEqual(llm.calls, 0)


class ReviewEndpointTests(TestCase):
    def setUp(self):
        for id_, d, amt, direction, cat, st in SEED:
            Transaction.objects.create(
                id=id_, account_id="a", posted_on=d, amount_cents=amt, direction=direction, currency="USD",
                merchant={"txn_000004": "Delta Air Lines"}.get(id_, "Figma" if cat == "software" else "M"),
                category=cat, description="", status=st, updated_at="2026-10-01T00:00:00Z",
            )
        SyncState.objects.create(id=1, last_synced_at=timezone.now(), last_attempt_ok=True)

    def test_seed_inbox(self):
        body = self.client.get("/api/review").json()
        self.assertEqual([r["id"] for r in body["results"]], ["txn_000004"])
        self.assertEqual(body["results"][0]["suggestion"]["category"], "travel")
        self.assertEqual(body["results"][0]["suggestion"]["source"], "rule")
        self.assertEqual((body["count"], body["total_cents"]), (1, 31275))

    def test_pages_cover_every_row_once(self):
        for i in range(6):
            add(f"p{i}", "Shop", None, posted_on="2026-10-14")  # same day as the seed row, so ids break the tie
        seen, cursor = [], None
        while True:
            body = self.client.get("/api/review", {"limit": 3, **({"cursor": cursor} if cursor else {})}).json()
            self.assertEqual(body["count"], 7)  # the whole inbox, not this page
            self.assertLessEqual(len(body["results"]), 3)
            seen += [r["id"] for r in body["results"]]
            cursor = body["next_cursor"]
            if not cursor:
                break
        self.assertEqual(seen, ["txn_000004", "p5", "p4", "p3", "p2", "p1", "p0"])

    def test_next_page_survives_categorizing_this_one(self):
        """The normal way to use the page: clear these rows, then load more."""
        for i in range(4):
            add(f"p{i}", "Shop", None, posted_on="2026-10-01")
        first = self.client.get("/api/review", {"limit": 2}).json()
        Transaction.objects.filter(id__in=[r["id"] for r in first["results"]]).update(category="office")
        second = self.client.get("/api/review", {"limit": 2, "cursor": first["next_cursor"]}).json()
        self.assertEqual([r["id"] for r in second["results"]], ["p2", "p1"])
        self.assertEqual(second["count"], 3)

    def test_bad_paging_400(self):
        for params in ({"limit": "0"}, {"limit": "101"}, {"cursor": "!!"}):
            self.assertEqual(self.client.get("/api/review", params).status_code, 400, params)

    def test_count_endpoint(self):
        self.assertEqual(self.client.get("/api/review/count").json(), {"count": 1, "total_cents": 31275})
        Transaction.objects.filter(id="txn_000004").update(category="travel")
        self.assertEqual(self.client.get("/api/review/count").json(), {"count": 0, "total_cents": 0})

    def test_other_and_credits(self):
        add("o", "Shop", "other")
        add("c", "Acme Studio LLC", None, direction="credit")
        ids = [r["id"] for r in self.client.get("/api/review").json()["results"]]
        self.assertIn("c", ids)  # a credit with no category is ambiguous: review it
        self.assertNotIn("o", ids)  # `other` is a deliberate choice

    def test_accept_clears_inbox_and_updates_summary(self):
        accepted = {"id": "txn_000004", "account_id": "a", "posted_on": "2026-10-14", "amount_cents": 31275,
                    "direction": "debit", "currency": "USD", "merchant": "Delta Air Lines", "category": "travel",
                    "description": "", "status": "pending", "updated_at": "2026-12-17T10:00:00Z"}
        with mock.patch.object(vendor, "update", return_value=accepted):
            r = self.client.patch("/api/transactions/txn_000004", {"category": "travel"}, content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get("/api/review").json()["count"], 0)
        summary = self.client.get("/api/summary", {"month": "2026-10"}).json()
        self.assertEqual(summary["uncategorized_cents"], 0)
        self.assertIn({"category": "travel", "spend_cents": 31275}, summary["by_category"])

    def test_new_figma_row_uses_history(self):
        add("f", "Figma", None, posted_on="2026-10-30")
        s = next(r for r in self.client.get("/api/review").json()["results"] if r["id"] == "f")["suggestion"]
        self.assertEqual((s["category"], s["source"]), ("software", "history"))
        self.assertIn("2 times", s["reason"])
