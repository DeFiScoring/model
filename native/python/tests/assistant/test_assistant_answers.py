"""Results that the legacy reference gave, so that every run compares with it, also one without Node.

To record again: DSI_LEGACY_REPO=DIR DSI_RECORD_INDEXES=1 pytest tests/assistant/test_assistant_answers.py
"""

from __future__ import annotations

import gzip
import json
import random

from assistant import claim_mutations
from assistant.assistant_drivers import Ours, node, plain
from assistant.assistant_support import FIXTURES, NOW, PRODUCT, RECORDING, Json, cache_repo, home_of, legacy_answers
from conftest import Repo

from dsi_intelligence.assistant.claims import Passage
from dsi_intelligence.assistant.support import judge_support
from dsi_intelligence.core.canonical import digest

FILE = FIXTURES / "legacy-answers.json.gz"
_JUDGE = """
import { readFileSync } from "node:fs";
const { root, cases } = JSON.parse(readFileSync(0, "utf8")), { judgeSupport } = await import(`${root}/src/assistant/support.mjs`);
process.stdout.write(JSON.stringify(cases.map((c) => { try { return judgeSupport(c.claim, new Map(Object.entries(c.evidence))); } catch (e) { return { error: e.name }; } })));
"""
EXPIRE, MISS = "Entries expire after 300 seconds.", "A miss returns null."


def _jobs() -> list[Json]:
    def reply(*claims: tuple[str, str]) -> Json:
        said = [{"text": t, "quote": q, "evidence": ["E1"]} for t, q in claims]
        body = {"claims": said, "uncertainty": ["The model is unsure 😀."], "missing": ["The route is live."]}
        return {"ok": True, "json": body, "run": {"model_digest": "a" * 64, "synthetic": True}, "tool_proposals": [{}], "tokens_in": 900, "tokens_out": 100}

    def decision(name: str, kind: str, outcome: str) -> Json:
        return {
            "schema": "dsi.decision.v1", "id": f"decision.{outcome}", "kind": "review", "outcome": outcome, "reason": "read", "policy_digest": None,
            "decided_by": {"id": name, "role": "independent-code-reviewer", "kind": kind}, "evidence_ids": [], "decided_at": NOW, "expires_at": "2026-07-01T00:00:00.000Z",
        }

    def backend(id: str, use: str, family: str, c: str, answer: Json) -> Json:
        config = {"allow_unqualified": True, "model_id": f"m-{id}", "model_digest": c * 64, "context_tokens": 16384, "memory_bytes": 10**9}
        return {"id": id, "use": use, "family": family, "config": config, "reply": answer}

    asked = "When do entries expire after a miss?"
    good = reply(("An entry lasts 5 minutes.", EXPIRE), (EXPIRE, EXPIRE), ("An entry lasts for 400 seconds.", EXPIRE), ("A null result stands for a miss.", MISS))
    verdicts = {**good, "json": {"verdicts": [{"item": 1, "outcome": "allow", "why": ""}, {"item": 2, "outcome": "deny", "why": ""}]}}
    names = {"person.reader": "reader", "model.local": "m1", "model.other": "m2"}
    reviews = [{"item": 0, "decision": decision("person.reader", "human", "allow")}, {"item": 1, "decision": decision("model.other", "model", "deny")},
               {"item": 0, "decision": decision("model.local", "human", "deny")}]
    return [
        {"do": "ask", "question": asked, "reply": good}, {"do": "ask", "question": asked, "reply": good, "reviews": reviews, "signed": True, "names": names},
        {"do": "ask", "question": asked, "reply": reply((EXPIRE, EXPIRE)), "role": "financial-mathematician"}, {"do": "ask", "question": asked, "reply": reply(("It is live.", MISS))},
        {"do": "ask", "question": "Who calls readCache?"}, {"do": "ask", "question": "Is it safe?"}, {"do": "ask", "question": asked, "scope": ["docs/"], "reply": good},
        {"do": "ask", "question": "q", "as_of": "2025-01-01T00:00:00Z"}, {"do": "search", "question": "entries null 😀"},
        {"do": "routed", "question": asked, "kind": "code", "backends": [backend("one", "author", "alpha", "a", good), backend("two", "challenger", "beta", "b", verdicts)]},
        {"do": "routed", "question": asked, "options": {}},
    ]


def _cases() -> list[Json]:
    generated = [*claim_mutations.mutations(3000, 21), *claim_mutations.amount_pairs(1500, 22)]
    return random.Random(23).sample(generated, 400)


def _expected_routed(job: Json, want: Json) -> Json:
    """Keep the recorded legacy result intact except for the documented native reporting changes."""
    expected = plain(want)
    if job["do"] != "routed":
        return expected
    routed = expected["ok"]["r"]
    if not job.get("backends"):
        routed["report"] = {
            "schema": "dsi.routed-run-report.v1", "model_use": "no_call", "attempts": [],
            "review": {"status": "not_run", "removed_claims": 0, "retained_claims": 0},
        }
        return expected

    # Legacy marked a partial objection as agreement and retained an unchecked draft note.
    # The native contract explicitly redacts the note, seals the resulting answer and names the objection.
    assert routed["route"]["review"] == "no_objection"
    routed["route"]["review"] = "partial_objection"
    step = routed["route"]["steps"][-1]
    assert step["status"] == "agreed" and step["reason"] == "claims_removed_after_objection"
    step["status"] = "partial_objection"
    answer = routed["answer"]
    assert answer["unchecked_model_notes"] == {"uncertainty": ["The model is unsure 😀."], "missing": []}
    answer["unchecked_model_notes"] = {"uncertainty": [], "missing": []}
    answer["notes_withheld"] += 1
    sealed = digest({k: v for k, v in answer.items() if k != "receipt"})
    assert sealed == "e8d796148759663f987231b4fec427165d03a84606b53dec7a6b0f730aad9090"
    receipt = answer["receipt"]
    receipt["id"] = f"receipt.ask.{sealed[:16]}"
    receipt["subject"]["digest"] = sealed
    receipt["output_digests"] = [sealed]
    routed["report"] = {
        "schema": "dsi.routed-run-report.v1", "model_use": "dispatched",
        "attempts": [
            {
                "kind": "model", "route": "development.one", "model_id": "m-one", "status": "answered",
                "tokens": 1000, "wall_ms": 0, "model_digest": "a" * 64, "dispatch": "dispatched",
                "synthetic": True, "accounting": "reported",
            },
            {
                "kind": "review", "route": "development.two", "model_id": "m-two", "status": "partial_objection",
                "tokens": 1000, "wall_ms": 0, "model_digest": "b" * 64, "dispatch": "dispatched",
                "synthetic": True, "accounting": "reported",
            },
        ],
        "review": {"status": "partial_objection", "removed_claims": 1, "retained_claims": 2},
    }
    return expected


def test_recorded_verdicts_and_answers_of_the_reference_are_reproduced(repo: Repo) -> None:
    commit, jobs = cache_repo(repo), _jobs()
    home = home_of(repo, commit)
    if RECORDING:
        cases = _cases()
        recorded = {
            "note": f"Made by the legacy reference from synthetic input for {PRODUCT}.", "claims": [[c, r] for c, r in zip(cases, node(_JUDGE, {"cases": cases}), strict=True)],
            "answers": legacy_answers(repo, home, commit, jobs),
        }
        FILE.write_bytes(gzip.compress(json.dumps(recorded, ensure_ascii=True, separators=(",", ":")).encode(), 9, mtime=0))
    given = json.loads(gzip.decompress(FILE.read_bytes()))
    assert len(given["claims"]) == 400
    for c, want in given["claims"]:
        got = judge_support(c["claim"], {k: Passage(**v) for k, v in c["evidence"].items()}, literal_needs_reader=False)
        assert got == want or ("error" in want and got["verdict"] == "withheld"), c
    for job, got, want in zip(jobs, Ours(repo, home, commit).answers(jobs), given["answers"], strict=True):
        assert got == _expected_routed(job, want), job
