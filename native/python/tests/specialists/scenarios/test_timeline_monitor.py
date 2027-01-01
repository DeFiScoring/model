"""Feed the same dated depth observations to the installed anomaly replay and the specialist."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from domain_tools.world import needs_programs
from specialists.scenarios.test_timeline import ONE, PROVIDERS, QUIET, Run, at, depth, shown
from specialists.scenarios.test_timeline import world as timeline_world
from workflows.workflow_support import ANOMALY, tape

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.workflows.calculation import AnomalyReplay, Calculation
from dsi_intelligence.workflows.request import check_cohort

world = timeline_world


def monitor_depth(run: Run, program: Path, *, reverse: bool = False) -> Calculation:
    monitor = tape(run.now, wrong=0)
    depths = [r for r in run.records if r["kind"] == "depth"]
    for row in monitor["records"]:
        # This projection supplies repeated provider measurements around the dated depth change.
        # The ID identifies the exact timeline event, or the synthetic calibration period.
        available = [r for r in depths if utc_ms(at(r["known"])) <= utc_ms(row["effective_at"])]
        known = available[-1] if available else None
        level = known["size"] if known is not None else 10
        source = digest(known)[:24] if known is not None else "calibration"
        row.update(network=ONE, id=f"depth.{source}.{row['id']}", metric="metric.reserve_balance",
                   unit="unit.reserve_token", value=f"{level}.00000000")
    if reverse:
        monitor["records"].reverse()
    # The native program treats input order as delivery order. Rebuild that order from
    # the dated evidence before handing it back to the program.
    monitor["records"].sort(key=lambda row: (row["first_known_at"], row["id"]))
    data = canonical(monitor).encode()
    cohort = check_cohort(data, {
        "as_of": run.now, "cohort": {"data": "synthetic", "network": ONE, "sha256": sha256(data), "max_age_ms": 5 * 60_000},
    })
    return asyncio.run(AnomalyReplay(program).calculate(cohort, program_sha256=sha256(program.read_bytes())))


@pytest.mark.skipif(not ANOMALY, reason="set DSI_ANOMALY_BIN to the installed dsi-anomaly")
@needs_programs
@pytest.mark.parametrize(("size", "claim", "change"), [
    (10, "In this scenario 12 units are sold.", False),
    (2, "In this scenario the sale is incomplete: 8 units stay unsold.", True),
])
def test_monitor_and_specialist_share_the_causal_depth_event(world: Any, size: int, claim: str, change: bool) -> None:
    record = depth(size)
    incident = Run(world, [*QUIET, *PROVIDERS, record])
    program = Path(ANOMALY).absolute()
    fresh, replay = monitor_depth(incident, program), monitor_depth(incident, program, reverse=True)
    assert fresh.result_digest == replay.result_digest and fresh.events == replay.events
    changes = [r for r in fresh.events if r["kind"] == "verdict" and r["category"] == "legitimate_change"]
    assert bool(changes) == change
    if change:
        observation = f"depth.{digest(record)[:24]}."
        assert changes[0]["direction"] == "down"
        assert at(record["known"]) <= changes[0]["at"] <= at(record["known"] - 2)
        assert any(e["id"].startswith(observation) for e in changes[0]["evidence"])

    # The simulation names what remains unsold. Observed lending exposure keeps its own evidence.
    assert shown(incident.liquidity) == [claim]
    assert [c["mark"] for c in incident.liquidity["claims"]] == ["simulated"]
    assert shown(incident.risk) == ["The ratio is 1/10."]
