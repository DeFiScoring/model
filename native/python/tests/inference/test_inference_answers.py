"""Known answers of the legacy reference. They stay after it is gone."""

from __future__ import annotations

from pathlib import Path

from inference.inference_support import Answers, in_loop, meter_with, rig, timeless
from legacy import needs_legacy

from dsi_intelligence.inference.gateway import estimate_context
from dsi_intelligence.inference.providers.loopback import parse_endpoint
from dsi_intelligence.inference.sidecar import sidecar_args
from dsi_intelligence.inference.structured import schema_problems, validate_against
from dsi_intelligence.telemetry.ledger import open_ledger

ANSWERS = Answers(Path(__file__).with_name("fixtures") / "known-answers.v1.json")


def test_known_answers() -> None:
    ANSWERS.check({
        "parseEndpoint": parse_endpoint, "schemaProblems": schema_problems, "validateAgainst": validate_against, "estimateContext": estimate_context,
        "sidecarArgs": lambda o: sidecar_args(**o),
    })


@in_loop
async def test_known_runs_with_their_digests_and_ledger() -> None:
    runs = ANSWERS.data["runs"]
    for c in runs["cases"]:
        ledger = open_ledger()
        f = rig(respond=lambda _, c=c: c["text"], ledger=ledger, meter=meter_with(ledger=ledger, owner="run-1"))
        assert f.gateway.tool == runs["tool"]
        assert timeless({"r": await f.gateway.submit(c["task"], c["request"]), "events": ledger.events()}) == c["result"]


@needs_legacy
def test_the_known_answers_are_those_of_the_legacy() -> None:
    ANSWERS.check_legacy()
