"""Exact portfolio results, receipt mutations and unavailable program handling."""

from __future__ import annotations

import os
import unittest
from copy import deepcopy
from unittest.mock import patch

from dsi_eval.core.canonical import digest
from dsi_eval.coverage import portfolios
from dsi_eval.coverage.__main__ import main
from dsi_eval.finance.oracle.observed import portfolio
from dsi_eval.finance.oracle.rounding import Refused


def _reply(case):
    q = case.call
    receipt = {k: q[k] for k in ("as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest")}
    receipt.update(
        {
            "schema": "dsi.domain-receipt/1",
            "call_digest": digest(q),
            "result_digest": digest(case.want["result"]),
            "state": case.want["state"],
            "reason": case.want["reason"],
            "basis": "observed",
            "evidence_class": "deterministic_calculation",
            "limitation": "Synthetic mutation fixture",
            "tool": {"name": "domain-tools", "version": "0.1.0", "digest": "b" * 64},
            "method": {
                "id": portfolios.METHOD,
                "version": "1",
                "units": portfolios.UNITS,
                "rounding": "as the contracts",
                "assumptions": portfolios.METHOD_ASSUMPTIONS,
                "sources": deepcopy(portfolios.PINNED_SOURCES),
                "independent_reference": None,
            },
        }
    )
    return {**deepcopy(case.want), "receipt": receipt, "receipt_digest": digest(receipt)}


class TestPortfolios(unittest.TestCase):
    def test_blank_or_duplicate_search_does_not_establish_coverage(self):
        invalid = (
            ([{"place": " ", "answered": True}], "search_place_required"),
            ([{"place": "morpho", "answered": True}, {"place": "morpho", "answered": False}], "search_place_listed_twice"),
        )
        for searched, reason in invalid:
            with self.assertRaises(Refused) as refused:
                portfolio({**portfolios.question(), "searched": searched}, portfolios.NOW)
            self.assertEqual(refused.exception.reason, reason)

    def test_exact_fractions_and_unknown_market_values(self):
        cases = {c.name: c for c in portfolios.cases()}
        fresh = cases["mixed_units"].want["result"]
        # Comet has 1,000 debt and 2.5 × 500 × 0.8 = 1,000 eligible collateral.
        # Morpho has ceil(2,000,000 × 10 / 5,000,000) = 4 debt; 25 × 2 × 0.8 = 40 eligible collateral.
        self.assertEqual([x["current"]["health_at_least"] for x in fresh["positions"]], ["1", "10"])
        self.assertEqual(fresh["current"]["lowest_health"], "1")
        self.assertEqual(cases["stale_boundary"].want["state"], "calculated")
        stale = cases["stale"].want["result"]
        self.assertEqual(stale["positions"][0]["contract"]["health_at_least"], "1")
        self.assertEqual(stale["positions"][0]["current"]["health_at_least"], "1/100000000000")
        self.assertIsNone(stale["positions"][0]["current"]["health_at_most"])
        self.assertEqual(stale["current"]["lowest_health_at_most"], "10")
        self.assertIsNone(stale["current"]["lowest_health"])
        rate = cases["missing_morpho_rate"].want["result"]["positions"][1]["current"]
        self.assertEqual((rate["health_at_least"], rate["health_at_most"]), (None, "10"))
        self.assertEqual(cases["duplicate_id"].want, {"error": "position_listed_twice"})
        self.assertTrue(cases["unsupported_aave"].unsupported)

    def test_snapshot_identity_and_tighter_freshness_have_distinct_outcomes(self):
        cases = {c.name: c for c in portfolios.cases()}
        for label, why in (
            ("missing_snapshot_block", "evidence_block_required"),
            ("other_snapshot_block", "evidence_block_mismatch"),
            ("mixed_snapshot_evidence", "evidence_block_mismatch"),
        ):
            self.assertEqual(cases[label].want, {"state": "abstained", "reason": why, "result": None})
        self.assertEqual(cases["call_age_boundary"].want["state"], "calculated")
        capped = cases["call_age_caps_price_age"]
        self.assertEqual((capped.call["max_age_seconds"], capped.call["input"]["max_price_age_seconds"]), (60, 3600))
        self.assertEqual(capped.want["state"], "partial")
        position = capped.want["result"]["positions"][0]
        self.assertEqual(position["contract"]["health_at_least"], "1")
        self.assertIsNone(position["current"]["liquidatable"])

    def test_a_partial_wallet_preserves_known_breach_and_withholds_aggregate_health(self):
        case = next(c for c in portfolios.cases() if c.name == "breach_with_partial_wallet")
        self.assertEqual(case.want["state"], "partial")
        # Comet has 2.5 × 400 × 0.8 = 800 eligible collateral against 1,000 debt.
        self.assertEqual(
            case.want["result"]["current"],
            {"state": "breach", "breached": ["breached"], "undetermined": ["unread"], "unanswered": ["unknown-market"], "lowest_health": None, "lowest_health_at_most": "4/5"},
        )

    def test_mutations_fail_even_after_recomputing_digests(self):
        case = next(c for c in portfolios.cases() if c.name == "stale")
        original = _reply(case)
        self.assertTrue(portfolios.agrees(case, original))
        mutations = (
            lambda a: a["result"]["positions"][0]["unread"][0].update(reason="fresh"),
            lambda a: a["result"]["positions"][0]["current"].update(health_at_most="1"),
            lambda a: a["result"]["positions"].reverse(),
            lambda a: a["result"]["current"]["unanswered"].append("venue"),
            lambda a: a["result"]["current"]["undetermined"].clear(),
            lambda a: a["receipt"]["method"].update(id="exposure.leverage"),
            lambda a: a["receipt"]["method"].update(units="whole USD"),
            lambda a: a["receipt"]["method"]["sources"][0].update(commit="3" * 40),
            lambda a: a["receipt"].update(as_of="2026-03-02T00:00:00Z"),
            lambda a: a["receipt"].update(revision="3" * 40),
            lambda a: a["receipt"].update(call_digest="4" * 64),
            lambda a: (a.update(state="calculated", reason=None), a["receipt"].update(state="calculated", reason=None)),
        )
        for mutate in mutations:
            a = deepcopy(original)
            mutate(a)
            a["receipt"]["result_digest"] = digest(a["result"])
            a["receipt_digest"] = digest(a["receipt"])
            self.assertFalse(portfolios.agrees(case, a), a)

    def test_missing_program_has_unrun_exit(self):
        with patch.dict(os.environ, {}, clear=True), patch("sys.stdout") as stdout:
            self.assertEqual(main(["portfolio"]), 6)
        self.assertIn('"unrun"', stdout.write.call_args.args[0])
