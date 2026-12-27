"""Digests that the legacy implementation computed. They stay after it is gone."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from catalog.catalog_support import POLICY, capture

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.intake.catalog.reconcile import reconcile_tabs
from dsi_intelligence.intake.catalog.synthetic import synthetic_register

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "snapshots.v1.json").read_text("utf-8"))["tabs"]


@pytest.mark.parametrize("tabs", [94, 95, 96])
def test_a_snapshot_and_its_reconciliation_have_the_legacy_digests(tabs: int) -> None:
    snapshot = capture(synthetic_register(tabs=tabs))["snapshot"]
    r = reconcile_tabs(policy=POLICY, observed=snapshot["tabs"])
    keys = ("source_key", "content_digest")
    assert {**{k: snapshot[k] for k in keys}, "snapshot": digest(snapshot), "reconciliation": digest(r), "totals": r["totals"]} == FIXTURE[str(tabs)]
