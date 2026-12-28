"""Shared helpers for the coverage tests. All names and values are invented."""

import unittest

from dsi_eval.core.canonical import loads
from dsi_eval.core.errors import ROOT, DsiError
from dsi_eval.coverage.generate import QUERY, SOURCE, observed
from dsi_eval.coverage.shares import coverage
from dsi_eval.coverage.snapshot import SCHEMA

LEGACY = "evaluation/network-coverage"
LEGACY_TESTS = ROOT / "test" / "evaluation" / "network-coverage"
BTC = {"home_network": "bitcoin", "family": "utxo"}


def hand_cases():
    return loads((LEGACY_TESTS / "hand-cases.v1.json").read_bytes())["cases"]


def snap(*rows, **over):
    return {"schema": SCHEMA, "currency": "USD", "sources": [SOURCE], "rows": list(rows), **over}


def cap(value):
    return {"market_cap": observed(value)}


class Case(unittest.TestCase):
    def fails(self, code, call, *args, kind="usage", **kwargs):
        with self.assertRaises(DsiError) as caught:
            call(*args, **kwargs)
        self.assertEqual((caught.exception.kind, caught.exception.code), (kind, code))
        return caught.exception

    def refuses(self, snapshot, code, **query):
        return self.fails(code, coverage, snapshot, {**QUERY, **query})
