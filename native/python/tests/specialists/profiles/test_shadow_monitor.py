from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from typing import Any

import pytest

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.specialists.profiles.demo import AS_OF, CTX, ONE, scripted, stand_in_tools, task
from dsi_intelligence.specialists.profiles.monitoring import admit_shadow
from dsi_intelligence.specialists.profiles.run import run_specialist

Json = dict[str, Any]
SUBJECT = f"{ONE}|market.one|price"


def request(at: str = AS_OF) -> Json:
    return task("cross-chain-reasoning", "finality-state", "What do the available synthetic records establish?", ["chain.finality"], as_of=at)


def explain(t: Json, replay: Json | None, seen: list[Json], *, say: str = "The finalized block is 1200.") -> Json:
    provider = scripted([{"type": "computed_figure", "text": say, "quotes": ["finalized_block: 1200"]}], seen)

    async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
        value = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
        return {"ok": True, "json": json.loads(value["text"]), "run": {}, "tool_proposals": []}

    shadow = None if replay is None else admit_shadow(replay, expected_digest=digest(replay), task=t, subject=replay["monitor"]["subject"])
    ctx = {**CTX, "revision_time": "2025-01-01T00:00:00Z"}
    return asyncio.run(run_specialist(t, tools=stand_in_tools, infer=infer, ctx=ctx, shadow=shadow))


def observation(*, disputed: bool = False) -> Json:
    evidence = {"id": "synthetic-head", "digest": "1" * 64, "event_at": AS_OF, "collected_at": AS_OF, "known_at": AS_OF}
    sources = [{"source": str(i), "upstream": f"up.{i}", "status": "reporting", "last": evidence, "progress": evidence} for i in range(2)]
    return {"schema": "dsi.synthetic-shadow-replay/1", "synthetic": True, "family": "synthetic-test", "seed": 70007,
            "input_digest": "2" * 64, "classifier": {"digest": "3" * 64, "findings": ["quiet"]}, "comparison": "same_availability_signal",
            "monitor": {"schema": "dsi.availability-shadow/1", "network": ONE, "subject": SUBJECT, "at": AS_OF,
                        "coverage": "covered", "feed_groups": 2, "node_groups": 2, "advancing_groups": 2, "chain_progress": "progress_observed",
                        "shared_failure_groups": [], "feeds": sources, "nodes": sources,
                        "removals": [{"block": "synthetic-orphan", "status": "evidence_requested", "groups": 1, "evidence": [evidence]}] if disputed else [],
                        "unresolved": ["verified_hash_linked_replay"] if disputed else [], "refusals": {},
                        "rhythms_digest": "4" * 64, "replay_digest": "5" * 64, "availability_digest": "6" * 64}}


def test_shadow_off_and_quiet_shadow_keep_the_normal_answer():
    t = request()
    off, quiet = explain(t, None, []), explain(t, observation(), [])
    assert off["status"] == quiet["status"] == "answered"
    assert "shadow_observation" not in off
    assert quiet["claims"] == off["claims"] and quiet["tool_receipts"] == off["tool_receipts"]
    assert quiet["shadow_observation"]["uncertainty"] == []


def test_one_unconfirmed_report_withholds_the_model_and_preserves_receipt_cautions():
    seen: list[Json] = []
    replay = observation(disputed=True)
    r = explain(request(), replay, seen, say="The reorganization is confirmed and the loss is 1200.")
    assert (r["status"], r["reason"], r["claims"], seen) == ("abstained", "shadow_evidence_incomplete", [], [])
    assert "shadow_reorganization_unverified" in r["uncertainty"] and r["escalation"]["needed"]
    assert "verified hash-linked replay" in " ".join(r["shadow_observation"]["explanations"])
    assert r["shadow_observation"]["replay"]["monitor"]["removals"][0]["evidence"][0]["digest"] == "1" * 64
    assert digest(replay) in r["receipt"]["input_digests"]
    assert r["receipt"]["subject"]["digest"] == digest({k: v for k, v in r.items() if k != "receipt"})
    assert next(c["outcome"] for c in r["receipt"]["checks"] if c["id"] == "check.shadow-availability") == "failed"


@pytest.mark.parametrize("change", ["wrong_chain", "wrong_subject", "later_report", "confirmed", "tampered_digest", "different_task"])
def test_shadow_admission_refuses_changed_scope_time_or_provenance(change):
    replay = deepcopy(observation(disputed=True))
    t = request()
    expected = digest(replay)
    if change == "wrong_chain":
        t["subject"]["chain_ids"] = ["eip155:10"]
    elif change == "wrong_subject":
        replay["monitor"]["subject"] += ".other"
    elif change == "later_report":
        replay["monitor"]["removals"][0]["evidence"][0]["known_at"] = "2026-03-01T00:00:01.000Z"
    elif change == "confirmed":
        replay["monitor"]["removals"][0]["status"] = "confirmed"
    elif change == "tampered_digest":
        replay["monitor"]["coverage"] = "dark"
    else:
        admitted = admit_shadow(replay, expected_digest=expected, task=t, subject=SUBJECT)
        with pytest.raises(DsiError, match="shadow_for_another_task"):
            admitted.for_task({**t, "question": "A different task"})
        return
    with pytest.raises(DsiError, match=r"shadow_(scope_mismatch|observation_malformed|replay_altered)"):
        admit_shadow(replay, expected_digest=expected if change == "tampered_digest" else digest(replay), task=t, subject=SUBJECT)
