"""Exact portfolio results and mutations, using a separate Rust program for integration."""

from __future__ import annotations

import os
import unittest
from copy import deepcopy
from unittest.mock import patch

from dsi_eval.core.canonical import digest
from dsi_eval.coverage import portfolios
from dsi_eval.coverage.__main__ import main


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

    def test_installed_reference(self):
        program = portfolios.from_environment(os.environ)
        if program is None:
            self.skipTest("set DSI_DOMAIN_PROGRAM and DSI_DOMAIN_PROGRAM_SHA256 for the installed Rust comparison")
        result = portfolios.evaluate(program, portfolios.cases())
        self.assertEqual(result["counts"], {"calculated": 9, "partial": 7, "refused": 10, "unsupported": 1, "incorrect": 0, "unrun": 0}, result)
