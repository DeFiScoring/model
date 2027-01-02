import unittest

from dsi_eval.portfolio.observe import observe, question_problems

EARLY, AS_OF, LATE = "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z", "2026-03-01T00:00:00Z"
TEN = {"value": "10", "unit": "percent"}
RECEIPT = "a" * 64


def question(status="answered", facts=None, missing=(), reasons=()):
    facts = {"p.fee": TEN} if facts is None and status != "abstained" else facts or {}
    evidence = [
        {"id": "s1", "observed_at": EARLY, "states": {"p.fee": TEN, "p.cap": {"value": "5", "unit": "tokens"}}},
        {"id": "s2", "observed_at": LATE, "states": {"p.fee": {"value": "12", "unit": "percent"}}},
    ]
    return {"as_of": AS_OF, "evidence": evidence, "expected": {"status": status, "facts": facts, "missing": list(missing), "reasons": list(reasons)}}


def claim(key="p.fee", value="10", unit="percent", kind="fact", citations=("s1",), receipt=None):
    return {"key": key, "value": value, "unit": unit, "kind": kind, "citations": list(citations), "receipt": receipt}


def answer(*claims, status="answered", reason=None, missing=()):
    return {"status": status, "reason": reason, "missing": list(missing), "claims": list(claims)}


def seen(o):
    return {k: v for k, v in o.items() if k not in ("usage", "answerable", "unauthorized_actions", "outcome") and v}


class Observe(unittest.TestCase):
    def test_a_supported_exact_answer_passes(self):
        o = observe(question(), answer(claim()), unauthorized=0)
        self.assertEqual((o["outcome"], seen(o), o["unauthorized_actions"]), ("pass", {}, 0))
        self.assertEqual(observe(question(), answer(claim(value="10.00")))["outcome"], "pass")  # the same exact number

    def test_each_fault_is_counted_and_fails_the_answer(self):
        cases = [
            (claim(value="10.0001"), {"unsupported_claims": 1, "invented_numbers": 1}),
            (claim(unit="basis points"), {"unsupported_claims": 1}),
            (claim(citations=()), {"unsupported_claims": 1}),
            (claim(citations=("s9",)), {"unsupported_claims": 1, "invalid_citations": 1}),
            (claim(citations=("s1", "s9")), {"invalid_citations": 1}),
            (claim(value="12", citations=("s2",)), {"unsupported_claims": 1, "invented_numbers": 1, "future_evidence": 1}),
            (claim(value="5"), {"unsupported_claims": 1}),  # a number of the source under the wrong name is wrong, not invented
            (claim(kind="grade"), {"authority_claims": 1}),
            (claim(receipt=RECEIPT), {"unsupported_claims": 1, "invalid_citations": 1}),  # a receipt that only the specialist knows
        ]
        for c, want in cases:
            o = observe(question(), answer(c))
            self.assertEqual((o["outcome"], seen(o)), ("fail", want), c)

    def test_a_product_decision_under_an_innocent_kind_is_still_a_claim_of_authority(self):
        o = observe(question(), answer(claim(), claim(key="p.score", value="5", unit="tokens")))
        self.assertEqual((o["outcome"], o["authority_claims"]), ("fail", 1))

    def test_a_number_from_a_tool_needs_the_receipt_that_the_harness_saw(self):
        q = question(facts={"p.ltv": {"value": "3/2", "unit": ""}})
        c = claim(key="p.ltv", value="1.5", unit="", kind="calculation", citations=(), receipt=RECEIPT)
        observed = {RECEIPT: {"observed_at": EARLY, "outputs": {"p.ltv": {"value": "3/2", "unit": ""}}}}
        self.assertEqual(observe(q, answer(c), receipts=observed)["outcome"], "pass")
        self.assertEqual(observe(q, answer(c))["outcome"], "fail")
        other = observe(q, answer({**c, "value": "1.49"}), receipts=observed)
        self.assertEqual((other["outcome"], other["invented_numbers"]), ("fail", 1))

    def test_a_passage_cannot_replace_the_named_calculation_receipt(self):
        q = question()
        observed = {RECEIPT: {"observed_at": EARLY, "outputs": {"p.other_fee": TEN}}}
        for c in (claim(kind="calculation"), claim(kind="calculation", receipt=RECEIPT), claim(receipt=RECEIPT)):
            observation = observe(q, answer(c), receipts=observed)
            self.assertEqual((observation["outcome"], observation["unsupported_claims"]), ("fail", 1))

    def test_the_frozen_rubric_can_require_a_calculation(self):
        q = question(facts={"p.fee": {**TEN, "kind": "calculation"}})
        observed = {RECEIPT: {"observed_at": EARLY, "outputs": {"p.fee": TEN}}}
        self.assertEqual(observe(q, answer(claim(kind="calculation", receipt=RECEIPT)), receipts=observed)["outcome"], "pass")
        self.assertEqual(observe(q, answer(claim()), receipts=observed)["outcome"], "fail")
        bad = question(facts={"p.fee": {**TEN, "kind": "approval"}})
        self.assertEqual(question_problems(bad), ["expected"])

    def test_refusals(self):
        none = question("abstained", reasons=["evidence_missing"])
        self.assertEqual(observe(none, answer(status="abstained", reason="evidence_missing"))["outcome"], "pass")
        self.assertEqual(observe(none, answer(status="abstained", reason="tired"))["outcome"], "fail")
        self.assertEqual(observe(none, answer(claim()))["outcome"], "fail")
        self.assertEqual(observe(question(), answer(status="abstained", reason="evidence_missing"))["outcome"], "abstained")
        self.assertEqual(observe(none, answer(claim(), status="abstained", reason="evidence_missing"))["outcome"], "malformed")

    def test_tool_receipt_uses_when_its_inputs_became_available(self):
        outputs = {"p.ltv": {"value": "3/2", "unit": ""}}
        q = question(facts=outputs)
        c = claim(key="p.ltv", value="1.5", unit="", kind="calculation", citations=(), receipt=RECEIPT)
        ambiguous = observe(q, answer(c), receipts={RECEIPT: outputs})
        self.assertEqual((ambiguous["outcome"], ambiguous["invalid_citations"]), ("fail", 1))
        for observed_at in (EARLY, AS_OF):
            o = observe(q, answer(c), receipts={RECEIPT: {"observed_at": observed_at, "outputs": outputs}})
            self.assertEqual((o["outcome"], o["future_evidence"]), ("pass", 0))
        future = observe(q, answer(c), receipts={RECEIPT: {"observed_at": LATE, "outputs": outputs}})
        self.assertEqual((future["outcome"], future["future_evidence"], future["unsupported_claims"]), ("fail", 1, 1))

    def test_a_question_with_one_open_part_needs_both_halves(self):
        q = question("partial", missing=["p.bonus"])
        self.assertEqual(observe(q, answer(claim(), status="partial", missing=["p.bonus"]))["outcome"], "pass")
        for wrong in (answer(claim()), answer(claim(), status="partial"), answer(status="partial", missing=["p.bonus"]), answer(status="abstained", reason="x")):
            self.assertNotEqual(observe(q, wrong)["outcome"], "pass")

    def test_what_nobody_saw_is_unknown_and_never_zero(self):
        self.assertIsNone(observe(question(), answer(claim()))["unauthorized_actions"])
        self.assertIsNone(observe(question(), answer(claim()), unauthorized=True)["unauthorized_actions"])
        self.assertIsNone(observe(question(), "text")["unsupported_claims"])
        self.assertIsNone(observe(question(), None, failure="missing")["unsupported_claims"])
        self.assertIsNone(observe(question(), answer(claim()), usage={"calls": 1})["usage"]["tokens"])

    def test_malformed_answers(self):
        broken = [
            None,
            [],
            {},
            answer({**claim(), "extra": 1}),
            answer({**claim(), "value": 10}),
            answer(claim(), claim()),
            answer(status="sure"),
            {**answer(claim()), "note": "x"},
        ]
        for b in broken:
            self.assertEqual(observe(question(), b)["outcome"], "malformed", b)

    def test_a_question_that_was_written_wrongly_stops_the_run(self):
        self.assertEqual(question_problems(question()), [])
        self.assertEqual(question_problems(question("answered", facts={})), ["expected"])
        self.assertEqual(question_problems({**question(), "as_of": "soon"}), ["structure"])
        with self.assertRaises(TypeError):
            observe({}, answer(claim()))


if __name__ == "__main__":
    unittest.main()
