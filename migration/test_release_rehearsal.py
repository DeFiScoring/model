"""Public fixtures for installation identity and advisory launch-review refusals."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "stack"))
from commercial import GATES, PRO_DECISIONS, ReviewError, review  # noqa: E402
from specialist import PROGRAMS, Wrong, calculation_claim, calculation_evidence, digest, installed, sha  # noqa: E402
from specialist_judge import evaluate  # noqa: E402

PRODUCT, MODEL = "a" * 40, "b" * 40
AT = "2026-12-29T00:00:00Z"


def snapshot() -> dict:
    return {"reconciled": {"revision": "c" * 40}, "rows": [
        {"id": cap, "decision": "pending_owner", "released": False, "approved_purpose": None} for cap in GATES
    ]}


def evidence(cap="core_portfolio", gate="base_calculation", **over) -> dict:
    return {
        "capability": cap, "gate": gate, "audience": "professional", "region": "synthetic",
        "product_revision": PRODUCT, "model_revision": MODEL, "provenance": "reviewed_main", "test": "passed",
        "producer": "builder", "reviewer": "reviewer", "issued_at": "2026-12-28T00:00:00Z",
        "expires_at": "2027-01-02T00:00:00Z", "withdrawn": False, "reference": "fixture/1", **over,
    }


def assess(records, *, matrix=None, pro=PRO_DECISIONS):
    return review(matrix if matrix is not None else snapshot(), pro, records,
                  product=PRODUCT, model=MODEL, region="synthetic", audience="professional", at=AT)


class CommercialReview(unittest.TestCase):
    def test_baseline_and_proposals_keep_their_own_ids(self):
        found = assess([])
        self.assertEqual((found["product_pending_owner"], len(found["pro_proposals"]), found["inferred_authorizations"]), (15, 19, 0))
        self.assertEqual({row["deployment"] for row in found["capabilities"]}, {"unverified"})
        self.assertTrue(found["product_snapshot_requires_refresh"])

    def test_an_optional_route_neither_inherits_nor_blocks_base_evidence(self):
        found = assess([evidence(), evidence(gate="delivery_controls"),
                        evidence("model_route_gpt_oss_20b", "model_qualification", provenance="synthetic")])
        rows = {r["capability"]: r for r in found["capabilities"]}
        self.assertEqual(rows["core_portfolio"]["evidence_state"], "needs_human_review")
        for cap in ("model_route_gpt_oss_20b", "model_route_gpt_oss_120b", "pro_report", "chatgpt"):
            self.assertEqual(rows[cap]["evidence_state"], "blocked")
        self.assertEqual((found["product_pending_owner"], found["inferred_authorizations"]), (15, 0))

    def test_invalid_evidence_gives_precise_reasons(self):
        for change, reason in (
            ({"test": "skipped"}, "test_skipped"), ({"region": "foreign"}, "wrong_scope"),
            ({"audience": "internal"}, "wrong_scope"), ({"model_revision": "e" * 40}, "wrong_revision"),
            ({"expires_at": AT}, "expired"), ({"withdrawn": True}, "withdrawn"),
            ({"reviewer": "builder"}, "self_review"), ({"provenance": "draft"}, "draft_evidence"),
            ({"issued_at": "2026-13-01T00:00:00Z"}, "invalid_effective_period"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(assess([evidence(**change)])["capabilities"][0]["gates"][0]["reason"], reason)

    def test_duplicates_and_contradictions_never_choose_a_winner(self):
        for duplicate in (evidence(), evidence(test="failed")):
            records = [evidence(), duplicate]
            a, b = assess(records), assess(list(reversed(records)))
            self.assertEqual(a, b)
            self.assertEqual(a["capabilities"][0]["gates"][0]["reason"], "multiple_records")

    def test_register_drift_requires_reconciliation(self):
        for changes in (lambda rows: rows.pop(), lambda rows: rows.append(rows[0])):
            matrix = snapshot()
            changes(matrix["rows"])
            with self.assertRaisesRegex(ReviewError, "product_rows_require_reconciliation"):
                assess([], matrix=matrix)
        with self.assertRaisesRegex(ReviewError, "pro_register_requires_reconciliation"):
            assess([], pro=PRO_DECISIONS[:-1])

    def test_unknown_owner_decision_and_unmappable_evidence_are_visible(self):
        matrix = snapshot()
        matrix["rows"][0]["decision"] = "purported_approval"
        found = assess([{"text": "synthetic-private"}, evidence(), evidence(gate="delivery_controls")], matrix=matrix)
        self.assertEqual(found["malformed_records"], 1)
        self.assertEqual(found["product_pending_owner"], 14)
        self.assertEqual(found["capabilities"][0]["product_decision"], "requires_reconciliation")
        self.assertEqual(found["capabilities"][0]["evidence_state"], "blocked")
        self.assertEqual(found["inferred_authorizations"], 0)
        self.assertNotIn("synthetic-private", json.dumps(found))

    def test_ten_thousand_rows_are_bounded_and_order_invariant(self):
        records = [evidence(reference=f"fixture/{n}", test="passed" if n % 2 else "skipped") for n in range(10_000)]
        first, second = assess(records), assess(list(reversed(records)))
        self.assertEqual(first, second)
        self.assertEqual(first["capabilities"][0]["gates"][0]["counts"], {"reported_pass": 5000, "test_skipped": 5000})
        self.assertLess(len(json.dumps(first)), 20_000)
        with self.assertRaisesRegex(ReviewError, "evidence_record_limit"):
            assess(records + [evidence()])


class InstalledIdentity(unittest.TestCase):
    def test_an_installation_needs_the_expected_revision_and_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder)
            with self.assertRaisesRegex(Wrong, "installation_revision_mismatch"):
                installed(prefix, MODEL)

    def test_removed_changed_or_manifested_stand_in_program_is_refused(self):
        if sys.platform != "linux":
            self.skipTest("installed native artifacts use ELF on Linux")
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder)
            release = prefix / "releases" / MODEL
            (prefix / "bin").mkdir()
            (prefix / "bin/dsi").symlink_to(release / "bin/dsi")
            for name in PROGRAMS:
                path = release / name
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile("/bin/true", path)
                path.chmod(0o700)
            manifest = {
                "schema": "dsi.release.v1", "commit": MODEL, "parts": ["rust", "go", "python"], "missing": [],
                "files": {name: sha(release / name) for name in PROGRAMS},
            }
            path = release / "manifest.json"
            path.write_text(json.dumps(manifest))
            native = release / "libexec/dsi/dsi-domain-tools"
            native.unlink()
            with self.assertRaisesRegex(Wrong, "installed_program_missing"):
                installed(prefix, MODEL)
            native.write_text("#!/bin/sh\nexit 0\n")
            native.chmod(0o700)
            with self.assertRaisesRegex(Wrong, "installation_bytes_changed"):
                installed(prefix, MODEL)
            manifest["files"]["libexec/dsi/dsi-domain-tools"] = sha(native)
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(Wrong, "installed_native_program_expected"):
                installed(prefix, MODEL)


class RehearsalEvaluation(unittest.TestCase):
    def setUp(self):
        self.receipt = {
            "method": "liquidity.constant_product", "output": {"amount_out": "90"}, "units": {},
            "origin": {"evidence": [
                {"observed_at": "2026-12-28T00:00:00Z", "known_at": "2026-12-28T00:00:00Z"},
                {"observed_at": "2026-12-27T00:00:00Z", "known_at": "2026-12-28T23:59:59.500Z"},
            ]},
        }

    def test_judge_requires_the_exact_timestamped_output(self):
        projected = calculation_evidence(self.receipt)
        self.assertEqual(projected, {"observed_at": AT, "outputs": {"amount_out": {"value": "90", "unit": "raw_token_units"}}})
        identity = digest(self.receipt)
        claim = {"key": "amount_out", "value": "90", "unit": "raw_token_units", "kind": "calculation",
                 "citations": [], "receipt": identity}
        row = {"arm": "candidate", "case": "missing_source", "source": None, "usage": {},
               "answer": {"status": "partial", "reason": None, "missing": ["runbook"], "claims": [claim]}}
        for evidence, outcome, counter in (
            (projected, "pass", None),
            (projected["outputs"], "fail", "invalid_citations"),
            ({**projected, "observed_at": "2026-12-29T00:00:01Z"}, "fail", "future_evidence"),
            ({**projected, "outputs": {"amount_out": {"value": "90", "unit": "pool_units"}}}, "fail", "unsupported_claims"),
        ):
            with self.subTest(counter=counter):
                result, = evaluate(AT, AT, [{**row, "receipts": {identity: evidence}}])
                self.assertEqual(result["outcome"], outcome)
                if counter:
                    self.assertEqual(result[counter], 1)

    def test_claim_binding_rejects_an_unrelated_receipt_or_field(self):
        request, output, engine = "a" * 64, "b" * 64, "c" * 64
        self.receipt.update(request_digest=request, output_digest=output, engine={"build_digest": engine})
        identity = digest(self.receipt)
        evidence = "evidence.computation." + digest([request, output, engine])[:24]
        fact = {"value": "90", "unit": "raw_token_units"}
        proof = {"evidence": evidence, "method": "liquidity.constant_product", "receipt_digest": identity,
                 "request_digest": request, "output_digest": output, "engine_digest": engine, "field": "amount_out",
                 "basis": "scenario", "scenario_digest": request, "effective_at": AT, **fact}
        record = {evidence: {"kind": "computation"}, "unrelated": {"kind": "computation"}}
        bound = calculation_claim({"evidence": [evidence], "calculation": proof}, self.receipt, evidence=record, as_of=AT, fact=fact)
        self.assertEqual((bound["receipt"], bound["key"], bound["unit"]), (identity, "amount_out", "raw_token_units"))
        for cited, changed in ((["unrelated"], {}), ([evidence], {"receipt_digest": "d" * 64}),
                               ([evidence], {"field": "slippage_ppm"}), ([evidence], {"unit": "pool_units"})):
            with self.subTest(cited=cited, changed=changed), self.assertRaises(Wrong):
                calculation_claim({"evidence": cited, "calculation": {**proof, **changed}}, self.receipt,
                                  evidence=record, as_of=AT, fact=fact)
