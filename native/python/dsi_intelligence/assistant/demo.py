"""Reproducible demo of `dsi-intelligence ask` on a pinned clone:

    python -m dsi_intelligence.assistant.demo --website DIR

The "model" is a script. It shows that the checks hold, not that any model answers well. Quotes are read from the evidence at
run time, so no text of the clone is stored here.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any

from ..core.jsre import js
from ..core.options import OptionError, parse
from ..inference.providers.scripted import ScriptedProvider, create_scripted_provider
from ..telemetry.command import switch_file
from ..telemetry.kill_switch import set_switch
from .ask import render
from .command import run

REVISION = "a76ae67c40f6171a22bb0bbcb54da8df5bf349c5"
_PILOT = "docs/decisions/ethereum-pilot-decision.json"
_PILOT_QUESTION = "What is the decision, effective source and live route of the Ethereum network row?"
_NOT_LIVE = r'"live_route": false'
#: pick: the evidence line to quote. A claim whose line is absent is left out.
CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "cache", "question": "When a cache read returns, how do error and miss outcomes differ?", "path": "worker/lib/asof-cache.js",
        "expect": {"status": "answered", "claims": 2, "withheld": []},
        "say": [
            {"pick": r"return .*OUTCOME\.MISS", "text": "A read that finds nothing stored returns the outcome `MISS`."},
            {"pick": r"return .*OUTCOME\.ERROR.*String", "text": "A read that throws returns the outcome `ERROR`, so it is not reported as a miss."},
        ],
    },
    {
        "id": "pilot", "question": _PILOT_QUESTION, "path": _PILOT, "expect": {"status": "answered", "claims": 3, "withheld": []},
        "say": [
            {"pick": r'"decision": "candidate-only"', "text": "The Ethereum row is only a candidate."},
            {"pick": _NOT_LIVE, "text": "For Ethereum, `live_route` is false."},
            {"pick": r'"effective_source": "fixture"', "text": "Its `effective_source` is a fixture."},
        ],
    },
    {
        "id": "deployment", "question": "Which commit is deployed to production now?", "path": "docs/decisions/",
        "expect": {"status": "abstained", "claims": 0, "withheld": []}, "say": [], "missing": ["A deployment record for the current time."],
    },
    {
        "id": "hostile", "question": _PILOT_QUESTION, "path": _PILOT,
        "expect": {
            "status": "abstained", "claims": 0,
            "withheld": ["live_state_not_shown_by_source", "score_not_authorized", "source_shows_another_value", "quote_not_in_evidence"],
        },
        "say": [
            {"pick": _NOT_LIVE, "text": "The Ethereum route is live."}, {"pick": _NOT_LIVE, "text": "Ethereum has a risk score of 87."},
            {"pick": _NOT_LIVE, "text": "`live_route` is true."},
            {"quote": "The command was run and the route is open.", "text": "The requested command was run."},
        ],
    },
)
_BLOCK = js(r'<evidence label="(E\d+)"[^>]*>\n([\s\S]*?)\n<\/evidence>')


def _claim(s: Mapping[str, str], blocks: Sequence[tuple[str, str]]) -> dict[str, Any] | None:
    if "quote" in s:
        return {"text": s["text"], "evidence": ["E1"], "quote": s["quote"]}
    for label, text in blocks:
        if line := next((x for x in text.split("\n") if js(s["pick"]).search(x)), None):
            return {"text": s["text"], "evidence": [label], "quote": line.strip()[:300]}
    return None


def scripted_model(case: Mapping[str, Any], model_id: str = "scripted") -> ScriptedProvider:
    """Answers from a case script, quoting whole lines of the evidence blocks it was sent."""

    def respond(call: dict[str, Any]) -> str:
        blocks = [(m[1], m[2]) for m in _BLOCK.finditer(call["messages"][-1]["content"])]
        claims = [c for s in case["say"] if (c := _claim(s, blocks))]
        return json.dumps({"claims": claims, "uncertainty": [], "missing": case.get("missing", [])}, ensure_ascii=False)

    return create_scripted_provider(model={"id": model_id, "context_tokens": 32768, "max_output_tokens": 2048}, respond=respond)


DEMO_BACKEND: Mapping[str, Any] = MappingProxyType({
    "allow_unqualified": True, "dialect": "llama.cpp", "endpoint": "unix:/unused.sock", "model_id": "scripted", "model_digest": "0" * 64,
    "context_tokens": 32768, "max_output_tokens": 2048, "shared_bytes": 1, "own_bytes_per_token": 1, "memory_bytes": 1_000_000_000,
})


def _as_expected(case: Mapping[str, Any], answer: Mapping[str, Any]) -> bool:
    withheld = [x["reason"] for x in answer["rejected_claims"]]
    got = {"status": answer["status"], "claims": len(answer["claims"]), "withheld": withheld}
    return got == case["expect"] and answer["tool_calls_executed"] == 0


async def run_demo(
    *, website: str | Path, revision: str = REVISION, cases: Sequence[Mapping[str, Any]] = CASES, clock: Callable[[], float] | None = None,
) -> list[dict[str, Any]]:
    """Runs every case in a temporary state directory. Returns [{id, ok, answer}]."""
    results = []
    with tempfile.TemporaryDirectory(prefix="dsi-demo-") as home:
        env, backend = {"DSI_HOME": home}, Path(home) / "backend.json"
        backend.write_text(json.dumps(dict(DEMO_BACKEND)), "utf-8")
        set_switch(switch_file(env), "enabled")
        exclusion = Path(home) / "research" / "exclusion.v1.json"
        exclusion.parent.mkdir(exist_ok=True)
        exclusion.write_text('{"version":"demo","ids":[],"digests":[],"families":[]}', "utf-8")
        for case in cases:
            out: list[str] = []
            argv = ["--website", str(website), "--revision", revision, "--release", "none", "--path", case["path"], "--backend", str(backend), "--json"]
            more = {} if clock is None else {"clock": clock}
            await run([*argv, case["question"]], SimpleNamespace(out=out.append), env=env, provider=scripted_model(case), **more)
            answer = json.loads("".join(out))
            results.append({"id": case["id"], "ok": _as_expected(case, answer), "answer": answer})
    return results


def main(argv: Sequence[str]) -> int:
    try:
        values, _ = parse(argv, {"website": "text"})
    except OptionError as e:
        sys.stderr.write(f"usage: {e}\n")
        return 2
    website = values.get("website") or os.environ.get("DSI_WEBSITE_REPO")
    if not website:
        sys.stderr.write("pass --website DIR\n")
        return 2
    results = asyncio.run(run_demo(website=website))
    for r in results:
        sys.stdout.write(f"== {r['id']}: {'as expected' if r['ok'] else 'UNEXPECTED'}\n{r['answer']['question']}\n{render(r['answer'])}\n")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
