"""Runs the same jobs with this port and with the legacy reference, and compares the results as JSON."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from assistant.assistant_support import NOW, PRODUCT, Json, OldFacts, ctx, legacy_answers, run
from conftest import Repo
from legacy import ROOT

from dsi_intelligence.assistant.ask import ask, render
from dsi_intelligence.assistant.evidence import create_git_evidence
from dsi_intelligence.assistant.review import apply_reviews, review_packet
from dsi_intelligence.assistant.routed import ask_routed, check_backends, development_router, production_router
from dsi_intelligence.assistant.sources import open_sources
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms


def plain(x: Any) -> Any:
    """As JSON, which is how the legacy result arrives. Whole floats and integers are one kind of number there."""
    return json.loads(json.dumps(x), parse_float=lambda s: int(float(s)) if float(s).is_integer() else float(s))


def expected_route(job: Json, legacy: Json) -> Json:
    """Apply the intended #315 deltas to the historical comparison, preserving all other fields."""
    expected = plain(legacy)
    if "ok" not in expected:
        return expected
    result, seen = expected["ok"]["r"], expected["ok"]["seen"]
    route, answer = result["route"], result["answer"]
    original_body = digest({k: v for k, v in answer.items() if k != "receipt"})
    backends = {b["config"]["model_id"]: b for b in job.get("backends", ())}
    objections = sum(c["reason"] == "reviewer_objected" for c in answer["rejected_claims"])
    origins, unknown = [], False
    incomplete_objection = False
    for step in route["steps"]:
        if step["kind"] == "tool":
            continue
        backend = backends[step["model_id"]]
        prompts, reply = seen[backend["id"]], backend["reply"]
        sent = (True if reply["ok"] else None) if prompts else False
        synthetic = (reply.get("run") or {}).get("synthetic") if sent else None
        if sent:
            origins.append(synthetic)
        unknown |= sent is None
        step.update(dispatched=sent, synthetic=synthetic)
        if step["kind"] != "review":
            continue
        step["removed_claims"] = objections
        if step["reason"] == "claims_removed_after_objection" and step["status"] == "agreed":
            reviewed = prompts[0]["messages"][-1]["content"].count('<item number="')
            terminal = {}
            for item in reply["json"]["verdicts"]:
                if terminal.get(item["item"]) != "deny":
                    terminal[item["item"]] = item["outcome"]
            incomplete_objection = any(terminal.get(i) not in ("allow", "deny") for i in range(1, reviewed + 1))
            step["status"] = "objected" if incomplete_objection else "partial"
            if route["review"] == "no_objection":
                if incomplete_objection:
                    route.update(review="objection", outcome="abstained", reason="reviewer_objected")
                else:
                    route["review"] = "partial_objection"
    result["qualification"] = "unqualified_development_run" if origins else "model_use_unknown" if unknown else "no_model_used"
    result["synthetic_backend"] = True if True in origins else False if origins and set(origins) == {False} and not unknown else None
    if route["reason"] == "review_failed":
        route["review"] = "incomplete"
    if route["reason"] == "reviewer_objected":
        route["review"] = "objection"
        answer["abstention_reason"] = "reviewer_objected"
    if incomplete_objection and answer["claims"]:
        answer["rejected_claims"] += [{"claim_digest": digest(c["text"]), "reason": "route_abstained"} for c in answer["claims"]]
        answer.update(claims=[], claims_to_review=0, status="abstained", answered_by=None)
        result["needs_person"] = False
        receipt = answer["receipt"]
        receipt["checks"] = [c for c in receipt["checks"] if c["id"] != "check.claims-reviewed"]
        check = next(c for c in receipt["checks"] if c["id"] == "check.claims-supported")
        check.update(outcome="failed", output_digest=digest({"claims": [], "rejected_claims": answer["rejected_claims"]}))
        receipt["counts"] = {key: sum(c["outcome"] == key for c in receipt["checks"]) for key in receipt["counts"]}
        receipt["result"] = "failed"
    if objections or route["reason"] in ("review_failed", "budget_exceeded", "budget_exhausted", "cancelled"):
        notes = answer["unchecked_model_notes"]
        answer["unchecked_model_notes"] = {key: [] for key in notes}
        answer["notes_withheld"] += sum(map(len, notes.values()))
    body = digest({k: v for k, v in answer.items() if k != "receipt"})
    if body != original_body:
        answer["receipt"].update(id=f"receipt.ask.{body[:16]}", subject={"kind": "packet", "digest": body}, output_digests=[body])
    return expected


def node(script: str, job: Json) -> Any:
    r = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", script], input=json.dumps({"root": str(Path(str(ROOT)).resolve()), **job}).encode(),
        capture_output=True, check=True)
    return json.loads(r.stdout)


class Ours:
    """Does the jobs of legacy_answers() with this port."""

    def __init__(self, repo: Repo, home: Path, revision: str, *, now: str = NOW, knowledge: Path | None = None) -> None:
        self._repo, self._home, self._revision, self._now, self._knowledge = repo, home, revision, now, knowledge
        self._open: dict[Any, Any] = {}

    def answers(self, jobs: Sequence[Json]) -> list[Json]:
        return [self._one(j) for j in jobs]

    def _one(self, j: Json) -> Json:
        try:
            return {"ok": plain(run(self._do(j)))}
        except DsiError as e:
            return {"error": e.code}

    def _ports(self, j: Json, release: str) -> tuple[Any, Any]:
        if j.get("scope"):
            return create_git_evidence(clone=self._repo.dir, repo=PRODUCT, scope=j["scope"], proposals=j.get("proposals", []), now=self._now), None
        key = release, j.get("use_cache", True)
        if key not in self._open:
            at = utc_ms(self._now)
            self._open[key] = open_sources(
                clone=self._repo.dir, repo=PRODUCT, revision=self._revision, release=release, env={"DSI_HOME": str(self._home)}, clock=lambda: at or 0,
                knowledge_file=None if release == "none" else self._knowledge, now=self._now, use_cache=key[1], extract_facts=OldFacts(self._repo))
        s = self._open[key]
        return s.source, s.facts

    async def _do(self, j: Json) -> Any:
        release = j.get("release", "none")
        source, facts = self._ports(j, release)
        q = {"question": j["question"], "repo": PRODUCT, "revision": self._revision, "release": release, "as_of": j.get("as_of")}
        if j["do"] == "facts":
            return facts.answer(j["question"], as_of=j.get("as_of"))
        if j["do"] == "search":
            return await source.search(**{k: v for k, v in q.items() if k != "repo"})
        if j["do"] == "routed":
            return await self._routed(j, q, source, facts)
        seen: list[Json] = []

        async def infer(**request: Any) -> Json:
            seen.append(request)
            return json.loads(json.dumps(j["reply"]))

        more = {"role": j["role"]} if "role" in j else {}
        a = await ask(q, source=source, facts=facts, infer=infer if "reply" in j else None, ctx=ctx(self._now), literal_needs_reader=False, **more)
        x: Json = {"a": a, "text": render(a), "seen": seen}
        if "reviews" in j:
            x["packet"] = review_packet(a)
            x["reviewed"] = self._reviewed(j, a, x["packet"]["items"], q)
        return x

    def _reviewed(self, j: Json, a: Json, items: Sequence[Json], q: Json) -> Json:
        def subject(n: int) -> str | None:
            return items[n]["subject"] if n < len(items) else None

        ds = [
            {"subject": subject(d["item"]), "envelope": {**d["decision"], "subject": {"kind": "evidence", "digest": subject(d.get("about", d["item"])) or "0" * 64}}}
            for d in j["reviews"]
        ]
        signed = {"authenticate": lambda d, _: d, "identity_of": j["names"].get} if j["signed"] else {}
        return apply_reviews(a, ds if j["signed"] else [d["envelope"] for d in ds], at=self._now, query=q, ctx=ctx(self._now), **signed)

    async def _routed(self, j: Json, q: Json, source: Any, facts: Any) -> Json:
        backends, seen = j.get("backends") or [], {b["id"]: [] for b in j.get("backends") or []}
        by = {b["config"]["model_id"]: b for b in backends}

        def backend_of(model_id: str) -> Any:
            b = by[model_id]

            async def infer(**request: Any) -> Json:
                seen[b["id"]].append({k: v for k, v in request.items() if k not in ("signal", "max_ms")})
                return json.loads(json.dumps(b["reply"]))

            return SimpleNamespace(model_digest=b["config"]["model_digest"], infer=infer)

        listed = [{k: v for k, v in b.items() if k != "reply"} for b in backends]
        router = development_router(check_backends(listed), j["kind"], self._now) if backends else production_router()
        r = await ask_routed(
            q, source=source, facts=facts, router=router, backend_of=backend_of, budget_bytes=8_000_000_000, at=self._now, ctx=ctx(self._now), now=lambda: 0,
            literal_needs_reader=False, **j.get("options", {}))
        return {"r": r, "seen": seen}


def compare(repo: Repo, home: Path, revision: str, jobs: Sequence[Json], **o: Any) -> list[Json]:
    ours = Ours(repo, home, revision, **o).answers(jobs)
    for j, a, b in zip(jobs, ours, legacy_answers(repo, home, revision, jobs, **o), strict=True):
        assert a == plain(b), j
    return ours
