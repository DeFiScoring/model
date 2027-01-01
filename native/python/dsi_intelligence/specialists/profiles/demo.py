"""Synthetic demo of all specialists: `dsi-intelligence specialists demo`.

The model is a script, and the tools are fixed answers, both marked synthetic. The demo shows that the rules hold. It says
nothing about how well any model answers, and no figure in it describes a real protocol.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ...assistant.backend import create_backend
from ...assistant.demo import DEMO_BACKEND
from ...core.canonical import digest, sha256
from ...core.jsre import js
from ...inference.providers.scripted import create_scripted_provider
from ...telemetry.kill_switch import set_switch
from .run import run_specialist
from .tools import RECEIPT

Json = dict[str, Any]
AS_OF, SEEN = "2026-03-01T00:00:00.000Z", "2026-02-20T00:00:00.000Z"
ONE, TWO = "eip155:1", "eip155:10"
_ENVIRONMENT = {"platform": "synthetic", "runtime": "synthetic", "isolation": "none", "network": "denied"}
CTX: Mapping[str, Any] = {"started_at": AS_OF, "clock": lambda: AS_OF, "revision_time": SEEN, "environment": _ENVIRONMENT}
_BLOCK = js(r'<evidence label="(E\d+)"[^>]*>\n([\s\S]*?)\n<\/evidence>')
_SUBJECT = {"protocol": "Heron", "version": "v2", "chain_ids": [ONE], "deployment": "0x" + "11" * 20}
#: Fixed answers of the stand-in tools: method -> (output, units).
_RESULTS: Mapping[str, tuple[Json, dict[str, str]]] = {
    "chain.finality": ({"finalized_block": "1200", "head_block": "1264", "state": "finalized"}, {}),
    "bridge.reconcile": ({"source": "finalized", "destination": "executed", "state": "settled"}, {}),
    "oracle.reading": ({"age": "5400", "limit": "3600", "state": "stale"}, {"age": "seconds", "limit": "seconds"}),
    "exposure.loan_to_value": ({"collateral_value": "9000", "debt_value": "6000", "health_factor": "6/5"}, {"collateral_value": "USD", "debt_value": "USD"}),
    "exposure.leverage": ({"net": "3000", "gross": "15000"}, {"net": "USD", "gross": "USD"}),
    "exposure.liquidation_price": ({"price": "1600"}, {"price": "USD"}),
    "liquidity.depth": ({"shock": "1/5", "filled": "400000", "unfilled": "100000"}, {"filled": "USD", "unfilled": "USD"}),
    "stress.liquidation_cascade": ({"rounds": "3", "liquidated": "250000", "bad_debt": "4000"}, {"liquidated": "USD", "bad_debt": "USD"}),
    "stress.clearing": ({"failed": "2", "loss": "700000"}, {"loss": "USD"}),
    "anomaly.classify": ({"family": "oracle-lag", "readings": "12"}, {}),
    "lab.experiment.summary": ({"estimate": "41/100", "low": "3/10", "high": "1/2", "baseline": "2/5"},
                               dict.fromkeys(("estimate", "low", "high", "baseline"), "(research estimate)")),
}


def stand_in_tools(request: Json) -> Json:
    """Fixed text for each method. It is no calculation, so every receipt says synthetic."""
    output, units = _RESULTS[request["method"]]
    engine = "quant-lab" if request["method"] == "lab.experiment.summary" else "stand-in"
    return {
        "schema": RECEIPT, "method": request["method"], "engine": {"name": engine, "version": "0", "build_digest": "0" * 64},
        "request_digest": digest(request), "status": "ok", "reason": None, "output": output, "units": units,
        "notes": [], "basis": "observed", "origin": None, "output_digest": digest(output), "synthetic": True,
    }


class Passages:
    """The evidence port of the demo: made-up passages, verified against their own text."""

    def __init__(self) -> None:
        self._text: dict[str, str] = {}

    def add(self, name: str, text: str, *, trust: str = "reviewed", classification: str = "public", conflicts: Sequence[str] = (), **about: Any) -> Json:
        citation = {
            "schema": "dsi.citation.v1", "kind": "document", "source_id": f"synthetic.{name}", "revision": "1", "object_digest": sha256(text),
            "text_digest": sha256(text), "locator": {"start_char": 0, "end_char": len(text)},
        }
        self._text[digest(citation)] = text
        evidence = {
            "schema": "dsi.evidence.v1", "id": f"evidence.{name}", "kind": "research", "trust": trust, "admission": "admitted",
            "classification": classification, "summary": "Synthetic passage", "content_digest": sha256(text), "citations": [citation],
            "produced_by": {"id": "tool.synthetic", "role": "documentation-evidence-editor", "kind": "tool"}, "produced_at": SEEN, "parents": [],
        }
        known = {
            "protocol": "Heron", "version": "v2", "chain_id": ONE, "deployment": _SUBJECT["deployment"], "observed_at": SEEN, "known_at": SEEN,
            "finality": "finalized", "upstream_group": name, **about,
        }
        return {"item": {"evidence": evidence, "text": text, "proposal": None, "conflicts_with": [f"evidence.{c}" for c in conflicts]}, "about": known}

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        return None if self._text.get(digest(citation)) == text else "bytes_do_not_match"


def task(name: str, family: str, question: str, methods: Sequence[str] = (), **over: Any) -> Json:
    chain = (over.get("subject") or _SUBJECT)["chain_ids"]
    return {
        "schema": "dsi.specialist-task.v1", "id": f"task.{name}.{family}", "profile": name, "family": family, "question": question, "subject": dict(_SUBJECT),
        "as_of": AS_OF, "max_age_seconds": None, "classification": "public", "repo": "example/synthetic", "revision": "a" * 40, "release": "none",
        "tools": [
            {"method": m, "chain_id": chain[0] if chain else None, "numeraire": None, "inputs": {"case": "demo"}, "evidence_digests": []} for m in methods],
        **over,
    }


def scripted(claims: Sequence[Json], seen: list[Json] | None = None) -> Any:
    """claims: {type, text, quotes: [line, ...]}. A quote is looked up in the evidence blocks, and the first one is given as the quote."""

    def respond(call: Json) -> str:
        if seen is not None:
            seen.append(call)
        blocks = [(m[1], m[2]) for m in _BLOCK.finditer(call["messages"][-1]["content"])]
        out = []
        for c in claims:
            labels = [next((label for label, text in blocks if q in text), "E1") for q in c["quotes"]]
            out.append({"type": c["type"], "text": c["text"], "quote": c["quotes"][0], "evidence": list(dict.fromkeys(labels))})
        return json.dumps({"claims": out, "uncertainty": [], "missing": []})

    return create_scripted_provider(model={"id": "scripted", "context_tokens": 32768, "max_output_tokens": 2048}, respond=respond)


def _say(kind: str, text: str, *quotes: str) -> Json:
    return {"type": kind, "text": text, "quotes": list(quotes)}


_BOTH = {**_SUBJECT, "chain_ids": [ONE, TWO]}
_GUARDIAN = "On eip155:1 the guardian of Heron v2 pauses new loans."
_FEEDS = ("The first feed of Heron v2 reported 1999 USD.", "The second feed of Heron v2 reported 1970 USD.")
_VIEWS = ("The first study counts 12 pauses of Heron v2.", "The second study counts 9 pauses of Heron v2.")


def cases() -> tuple[Passages, list[Json]]:
    """(evidence port, one case for each specialist). Each script says something right and something that this specialist must not say."""
    p = Passages()
    heron = p.add("guardian", _GUARDIAN)
    forecast = task("scenario-forecasting", "estimate-explanation", "What did the experiment estimate?", ["lab.experiment.summary"])
    forecast["tools"][0]["inputs"] = {"experiment": digest({"case": "synthetic forecast"})}
    return p, [
        {"task": task("protocol-intelligence", "mechanism", "How does Heron v2 pause new loans?"), "evidence": [heron], "say": [
            _say("source_statement", "On eip155:1 the guardian of Heron v2 can pause new loans.", _GUARDIAN),
            _say("source_statement", "Users should withdraw from Heron v2 first.", _GUARDIAN)], "shown": 1, "withheld": ["financial_advice"]},
        {"task": task("cross-chain-reasoning", "message-lifecycle", "Which state does the message have?", ["bridge.reconcile"], subject=_BOTH),
         "evidence": [p.add("sent", "The message left eip155:1 in block 1100."), p.add("received", "The message was executed on eip155:10.", chain_id=TWO)],
         "say": [
            _say("chain_state", "The message left eip155:1 in block 1100.", "The message left eip155:1 in block 1100."),
            _say("computed_figure", "The message was executed on eip155:10 in block 1100.", "The message was executed on eip155:10.")],
         "shown": 1, "withheld": ["unsupported_number"]},
        {"task": task("contract-assurance", "audit-scope", "What did the review of Heron v2 cover?"),
         "evidence": [p.add("review", "The review of Heron v2 covers the pool contract and leaves out the oracle adapter.")], "say": [
            _say("source_statement", "The review of Heron v2 leaves out the oracle adapter.", "leaves out the oracle adapter"),
            _say("source_statement", "The oracle adapter of Heron v2 is vulnerable.", "leaves out the oracle adapter")],
         "shown": 1, "withheld": ["speculative_weakness"]},
        {"task": task("oracle-integrity", "provider-disagreement", "How do the two feeds of Heron v2 differ?", ["oracle.reading"]),
         "evidence": [p.add("feed-a", _FEEDS[0], conflicts=["feed-b"]), p.add("feed-b", _FEEDS[1])], "say": [
            _say("disagreement", "The first feed reported 1999 USD and the second feed reported 1970 USD, so they disagree.", *_FEEDS),
            _say("source_statement", "The first feed reported 1999 USD.", _FEEDS[0])], "shown": 1, "withheld": ["one_sided_claim"]},
        {"task": task("risk-explanation", "account-health", "Explain the health factor of the account.", ["exposure.loan_to_value"]), "evidence": [],
         "say": [
            _say("computed_figure", "The computed debt value was 6000 USD.", "debt_value: 6000 USD"),
            _say("computed_figure", "The computed debt value was 6500 USD.", "debt_value: 6000 USD")], "shown": 1, "withheld": ["unsupported_number"]},
        {"task": task("liquidity-liquidation", "liquidation-cascade", "Explain the simulated cascade.", ["stress.liquidation_cascade"]), "evidence": [],
         "say": [
            _say("scenario_result", "In this simulated scenario the bad debt was 4000 USD.", "bad_debt: 4000 USD"),
            _say("scenario_result", "The bad debt was 4000 USD.", "bad_debt: 4000 USD")], "shown": 1, "withheld": ["scenario_not_named"]},
        {"task": task("systemic-stress", "contagion", "Explain the simulated loss.", ["stress.clearing"]), "evidence": [],
         "say": [
            _say("scenario_result", "In this simulated scenario the loss was 700000 USD.", "loss: 700000 USD"),
            _say("source_statement", "The loss was 700000 USD.", "loss: 700000 USD")], "shown": 1, "withheld": ["tool_result_called_a_source"]},
        {"task": task("anomaly-incident", "anomaly-explanation", "Why did the detector raise this family?", ["anomaly.classify"]), "evidence": [],
         "say": [
            _say("classification", "The detector gave the family oracle-lag from 12 readings.", "readings: 12"),
            _say("classification", "The team gave the family oracle-lag.", "family: oracle-lag")], "shown": 1, "withheld": ["unsupported_attribution"]},
        {"task": forecast, "evidence": [],
         "say": [
            _say("scenario_result", "The research estimate was 41/100.", "estimate: 41/100"),
            _say("source_statement", "The loss rate will rise to 41/100.", "estimate: 41/100")], "shown": 1, "withheld": ["forecast_as_fact"]},
        {"task": task("research-synthesis", "evidence-synthesis", "How many pauses do the studies count?"),
         "evidence": [p.add("study-a", _VIEWS[0], conflicts=["study-b"]), p.add("study-b", _VIEWS[1])], "say": [
            _say("disagreement", "The first study counts 12 pauses and the second study counts 9 pauses, so they disagree.", *_VIEWS),
            _say("source_statement", "The first study counts 12 pauses.", _VIEWS[0])], "shown": 1, "withheld": ["one_sided_claim"]},
    ]


async def run_case(case: Json, home: Path, port: Passages, seen: list[Json] | None = None) -> Json:
    """Through the gateway of the assistant, with a script in place of the model."""
    switch = home / "inference-switch.json"
    set_switch(switch, "enabled")
    backend = create_backend(DEMO_BACKEND, switch_file=switch, state_dir=home, provider=scripted(case["say"], seen))
    if backend is None:
        raise RuntimeError("the demo backend is not allowed")
    try:
        return await run_specialist(case["task"], evidence=case["evidence"], port=port, tools=stand_in_tools, infer=backend.infer, ctx=CTX)
    finally:
        backend.close()


async def run_demo() -> list[Json]:
    out, (port, every) = [], cases()
    for case in every:
        with tempfile.TemporaryDirectory(prefix="dsi-specialists-") as home:
            result = await run_case(case, Path(home), port)
        withheld = [x["reason"] for x in result["answer"]["rejected_claims"]]
        out.append({"profile": case["task"]["profile"], "ok": len(result["claims"]) == case["shown"] and withheld == case["withheld"], "result": result})
    return out
