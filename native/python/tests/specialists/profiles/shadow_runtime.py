"""Explicit installed-Rust replay check. An absent executable makes this test fail."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from specialists.profiles.test_shadow_monitor import explain, request

from dsi_intelligence.core.canonical import sha256

CASES = (
    ("steady_quiet", 9, "covered", "progress_observed", None, None),
    ("one_reorg_report", 43, "covered", "progress_observed", None, None),
    ("one_reorg_report", 45, "covered", "progress_observed", None, "evidence_requested"),
    ("mirrored_reorg_reports", 44, "covered", "insufficient_quorum", None, "evidence_requested"),
    ("two_reorg_reports", 39, "covered", "progress_observed", None, "corroborated_report"),
    ("total_silence", 48, "dark", "insufficient_quorum", "silent", None),
    ("all_feeds_dark", 48, "dark", "progress_observed", "silent", None),
    ("chain_stands_feeds_dark", 38, "dark", "progress_unconfirmed", "silent", None),
    ("mirrors_dark", 46, "degraded", "progress_observed", "silent", None),
    ("no_value_answers", 50, "degraded", "progress_observed", "missing_observation", None),
    ("repeats_only", 46, "degraded", "progress_observed", "stale_report", None),
    ("corrections_while_silent", 38, "degraded", "progress_observed", "stale_report", None),
    ("two_outages_and_recovery", 50, "degraded", "progress_observed", "silent", None),
    ("two_outages_and_recovery", 60, "covered", "progress_observed", None, None),
    ("two_outages_and_recovery", 79, "degraded", "progress_observed", "silent", None),
)


@pytest.fixture(scope="module")
def binary() -> Path:
    path, expected = os.getenv("DSI_AVAILABILITY_SHADOW_PROGRAM"), os.getenv("DSI_AVAILABILITY_SHADOW_SHA256")
    assert path and expected, "shadow replay unrun: set the installed example path and its SHA-256"
    program = Path(path).resolve(strict=True)
    assert sha256(program.read_bytes()) == expected
    return program


def replay(binary: Path, family: str, tick: int, *args: str) -> dict[str, Any]:
    raw = subprocess.check_output([str(binary), family, "70007", str(tick), *args], env={}, timeout=45)
    assert len(raw) <= 1 << 20
    return json.loads(raw)


@pytest.mark.parametrize(("family", "tick", "coverage", "progress", "feed_status", "removal"), CASES)
def test_seeded_rust_shadow_reaches_the_specialist(binary, family, tick, coverage, progress, feed_status, removal):
    trace = replay(binary, family, tick)
    assert trace == replay(binary, family, tick, "restart-reverse")
    monitor = trace["monitor"]
    assert (monitor["coverage"], monitor["chain_progress"]) == (coverage, progress)
    if feed_status is not None:
        assert feed_status in [f["status"] for f in monitor["feeds"]]
    if family == "mirrors_dark":
        assert ["feed:feed.a", "feed:feed.d"] in monitor["shared_failure_groups"]
    statuses = {r["status"] for r in monitor["removals"]}
    assert statuses == ({removal} if removal is not None else set())
    seen: list[dict[str, Any]] = []
    result = explain(request(monitor["at"]), trace, seen)
    if coverage != "covered" or removal is not None:
        assert (result["status"], result["claims"], seen) == ("abstained", [], [])
        assert result["shadow_observation"]["uncertainty"] and result["escalation"]["needed"]
    else:
        assert result["status"] == "answered" and seen
