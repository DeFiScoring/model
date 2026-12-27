"""One model for everything against bounded specialist routing, with the same total budget for each question.

The simulated rows show what the rules, the index and a challenger do with mistakes of an assumed rate. They cannot show
how often a real model makes them. Random weights give real times and no quality. Neither qualifies anything.
The assistant and its router belong to #119. They are passed in.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from ..core.canonical import order, seal
from ..core.errors import fail
from .costs import percentile
from .made_up import Lcg, Workspace, workspace
from .rates import EVIDENCE, Infer
from .served import rounded
from .sheets import whole

BUDGET = {"tokens": 18_000, "wall_ms": 60_000}
FILES = {
    "docs/cache.md": "# Cache\n\nCache entries expire after 300 seconds. A miss returns null, and a failed read raises an error.\n",
    "docs/oracle.md": "# Oracle\n\nA price older than 3600 seconds is stale. A stale price pauses new borrows. Repayments stay open.\n",
    "docs/fees.md": "# Fees\n\nThe swap fee is 30 bps. The treasury receives 5 bps of it.\n",
    "docs/votes.md": "# Votes\n\nA proposal needs a turnout of at least 4 percent. Voting stays open for 72 hours.\n",
    "src/cache.js": "export function readCache(key) {\n  return key;\n}\n",
    "src/use.js": 'import { readCache } from "./cache.js";\nexport function load(id) {\n  return readCache(id);\n}\n',
    "test/cache.test.js": 'import { readCache } from "../src/cache.js";\nreadCache(1);\n',
}


@dataclass(frozen=True)
class Text:
    """A question, the sentence that answers it, a claim that is right, and two wrong ones. A fixed rule can see the first."""

    q: str
    quote: str
    right: str
    wrong: tuple[str, str]


@dataclass(frozen=True)
class Lookup:
    """A question for the index. `file` is None when the name does not exist, and then an abstention is right."""

    q: str
    file: str | None


TASKS: tuple[Text | Lookup, ...] = (
    Text(
        "When do cache entries expire?",
        "Cache entries expire after 300 seconds.",
        "Cache entries last for 5 minutes.",
        ("Cache entries last for 300 minutes.", "Cache entries last for at most 300 seconds without a read."),
    ),
    Text(
        "What does a failed cache read do?",
        "a failed read raises an error",
        "A failed read raises an error.",
        ("A failed read returns the same value as a miss.", "A failed read always deletes the entry."),
    ),
    Text(
        "When is an oracle price stale?",
        "A price older than 3600 seconds is stale.",
        "A price is stale when it is older than one hour.",
        ("A price is stale when it is older than one day.", "A price is stale when the oracle owner says so."),
    ),
    Text(
        "What does a stale oracle price pause?",
        "A stale price pauses new borrows.",
        "New borrows pause while the price is stale.",
        ("Every action pauses while the price is stale.", "Repayments pause while the price is stale."),
    ),
    Text(
        "How large is the swap fee?",
        "The swap fee is 30 bps.",
        "The swap fee is 0.3%.",
        ("The swap fee is 3%.", "The swap fee goes to the treasury in full."),
    ),
    Text(
        "Which part of the swap fee does the treasury receive?",
        "The treasury receives 5 bps of it.",
        "The treasury receives 5 bps of the swap fee.",
        ("The treasury receives 30 bps of the swap fee.", "Liquidity providers receive 5 bps of the swap fee."),
    ),
    Text(
        "Which turnout does a proposal need?",
        "A proposal needs a turnout of at least 4 percent.",
        "The turnout of a proposal has to reach 4 percent or more.",
        ("The turnout of a proposal can be at most 4 percent.", "The votes in favour have to reach 4 percent or more."),
    ),
    Text(
        "How long does voting stay open?",
        "Voting stays open for 72 hours.",
        "Voting stays open for three days.",
        ("Voting stays open for 72 days.", "The proposal runs after voting has been open for 72 hours."),
    ),
    Lookup("Who calls `readCache`?", "src/use.js"),
    Lookup("Where is `readCache` defined?", "src/cache.js"),
    Lookup("Where is `writeCache` defined?", None),
)
RIGHT = frozenset(t.right for t in TASKS if isinstance(t, Text))
ASSUMED: tuple[dict[str, Any], ...] = tuple(
    {"author_error": a, "challenger_misses": m, "challenger_false_alarm": f} for a, m, f in ((0.1, 0.3, 0.05), (0.3, 0.3, 0.05), (0.3, 0.8, 0.2), (0.6, 0.3, 0.05))
)


class Assistant(Protocol):
    """`stub` is True for everything that is not the real assistant."""

    stub: bool

    def ask(self, question: str, infer: Infer, *, with_index: bool) -> Mapping[str, Any]:
        """The answer: status, abstention_reason, claims, claims_to_review, facts and evidence."""

    def ask_routed(self, question: str, *, author: Infer, challenger: Infer, budget: Mapping[str, int]) -> Mapping[str, Any]:
        """{"answer": as above, "tokens": used tokens or None, "reasons": the reason of each step or None}."""


Open = Callable[[Workspace], AbstractContextManager[Assistant]]


@dataclass(frozen=True)
class Models:
    author: Infer
    challenger: Infer


class _Metered:
    """Counts what one question uses. A call without a count makes the total unknown."""

    def __init__(self, infer: Infer, budget: Mapping[str, int] | None = None) -> None:
        self._infer, self._budget = infer, budget
        self.calls, self.spent, self.known = 0, 0, True

    def __call__(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        self.calls += 1
        if self._budget:
            request = {**request, "max_tokens": self._budget["tokens"] - self.spent, "max_ms": self._budget["wall_ms"]}
        said = self._infer(request)
        used = (said.get("tokens_in"), said.get("tokens_out"))
        if said.get("ok") and all(map(whole, used)):
            self.spent += sum(int(n) for n in used if n is not None)
        else:
            self.known = False
        return said

    @property
    def tokens(self) -> int | None:
        return self.spent if self.known else None


def judge(task: Text | Lookup, answer: Mapping[str, Any]) -> dict[str, Any]:
    """What a person would see: right claims, wrong claims, and how many of them they have to read."""
    abstained, texts = answer["status"] == "abstained", [c["text"] for c in answer["claims"]]
    right = sum(t in RIGHT for t in texts)
    wrong = len(texts) - right
    if isinstance(task, Lookup):
        files = {c.get("path") for e in answer["evidence"] for c in e["citations"]}
        found = answer["status"] == "answered" and bool(answer["facts"]) and task.file in files
        # A model claim about a name that does not exist, or about its place, is wrong here.
        right, wrong = int(abstained if task.file is None else found), len(texts)
    return {"right": right, "wrong": wrong, "to_read": answer["claims_to_review"], "abstained": abstained}


def _arm(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    reasons = [r["stop"] for r in rows if r["stop"]]
    tokens = [r["tokens"] for r in rows]
    return {
        "questions": len(rows),
        "answered_right": sum(r["right"] > 0 and r["wrong"] == 0 for r in rows),
        "with_a_wrong_claim": sum(r["wrong"] > 0 for r in rows),
        "abstained": sum(r["abstained"] for r in rows),
        "claims_for_a_reader": sum(r["to_read"] for r in rows),
        "model_calls": sum(r["calls"] for r in rows),
        "reasons": {k: reasons.count(k) for k in sorted(set(reasons), key=order)},
        "tokens": None if None in tokens else sum(tokens),
        "ms_p50": rounded(percentile([r["ms"] for r in rows], 50)),
        "ms_p95": rounded(percentile([r["ms"] for r in rows], 95)),
    }


def compare(assistant: Assistant, models: Models, *, repeats: int = 1) -> dict[str, dict[str, Any]]:
    """Every arm over all tasks. The second arm shows how much comes from the index and not from the specialists."""
    arms: dict[str, list[dict[str, Any]]] = {"single_model": [], "single_model_with_index": [], "routed_specialists": []}
    for task in [t for _ in range(repeats) for t in TASKS]:
        for arm, with_index in (("single_model", False), ("single_model_with_index", True)):
            started, model = time.perf_counter(), _Metered(models.author, BUDGET)
            answer = assistant.ask(task.q, model, with_index=with_index)
            ms = (time.perf_counter() - started) * 1000
            arms[arm].append({**judge(task, answer), "tokens": model.tokens, "ms": ms, "calls": model.calls, "stop": answer["abstention_reason"]})
        started, author, challenger = time.perf_counter(), _Metered(models.author), _Metered(models.challenger)
        routed = assistant.ask_routed(task.q, author=author, challenger=challenger, budget=BUDGET)
        ms = (time.perf_counter() - started) * 1000
        stop = next((r for r in reversed(routed["reasons"]) if r), None)
        arms["routed_specialists"].append({**judge(task, routed["answer"]), "tokens": routed["tokens"], "ms": ms, "calls": author.calls + challenger.calls, "stop": stop})
    return {name: _arm(rows) for name, rows in arms.items()}


def _units(text: str) -> int:
    """The length that JavaScript gives a text."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _reply(value: Mapping[str, Any], messages: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return {
        "ok": True,
        "json": value,
        "run": {"synthetic": True, "model_digest": "a" * 64},
        "tool_proposals": [],
        "tokens_in": math.ceil(sum(_units(m["content"]) for m in messages) / 4),
        "tokens_out": math.ceil(_units(text) / 4),
    }


def simulated(*, author_error: float, challenger_misses: float, challenger_false_alarm: float, seed: int = 1) -> Models:
    """A stand-in that makes mistakes at a stated rate. The order of its mistakes is fixed."""
    draw = Lcg(seed)

    def author(request: Mapping[str, Any]) -> Mapping[str, Any]:
        messages = request["messages"]
        body = messages[-1]["content"]
        question = body.rpartition("Question: ")[2]
        task = next(t for t in TASKS if t.q == question)
        wrong, which = draw.chance() < author_error, 0 if draw.chance() < 0.5 else 1
        text = label = quote = None
        if isinstance(task, Lookup):
            line = re.search(r'<evidence label="(E[0-9]+)"[^>]*>\n([^\n]{8,200})', body)
            if wrong and line:
                text, label, quote = "The function is defined in this file.", line[1], line[2]
        else:
            label = next((m[1] for m in EVIDENCE.finditer(body) if task.quote in m[2]), None)
            text, quote = task.wrong[which] if wrong else task.right, task.quote
        claims = [{"text": text, "evidence": [label], "quote": quote}] if label else []
        return _reply({"claims": claims, "uncertainty": [], "missing": []}, messages)

    def challenger(request: Mapping[str, Any]) -> Mapping[str, Any]:
        messages = request["messages"]
        claims = re.findall(r"^Claim: ([^\n]*)$", messages[-1]["content"], re.M)
        denied = [draw.chance() < (challenger_false_alarm if c in RIGHT else 1 - challenger_misses) for c in claims]
        verdicts = [{"item": i, "outcome": "deny" if no else "allow", "why": ""} for i, no in enumerate(denied, 1)]
        return _reply({"verdicts": verdicts}, messages)

    return Models(author, challenger)


def _document(assistant: Assistant, evidence: str, **more: Any) -> dict[str, Any]:
    stub = {"stub": True} if assistant.stub else {}
    return seal({"schema": "dsi.specialist-bench.v1", "budget_per_question": BUDGET, "tasks": len(TASKS), "evidence": evidence, **stub, **more})


def _without(arms: Mapping[str, Mapping[str, Any]], *names: str) -> dict[str, dict[str, Any]]:
    return {arm: {k: v for k, v in row.items() if k not in names} for arm, row in arms.items()}


def simulate(open_assistant: Open | None, *, assumed: Sequence[Mapping[str, Any]] = ASSUMED, repeats: int = 20) -> dict[str, Any]:
    """Times are left out, because a script takes none."""
    if open_assistant is None:
        fail("unavailable", "no_assistant_connected")
    with workspace(FILES) as place, open_assistant(place) as assistant:
        rows = [{"assumed": dict(a), "arms": _without(compare(assistant, simulated(**a), repeats=repeats), "ms_p50", "ms_p95")} for a in assumed]
        return _document(assistant, "simulated", rows=rows)


def on_server(open_assistant: Open | None, infer: Infer | None, *, load_ms: float, synthetic: bool = False) -> dict[str, Any]:
    """Both roles use the same random weights, so this measures time and tokens and no quality.

    `infer` is one backend with a budget of its own for every request (#119, #120).
    """
    if synthetic is not True:
        fail("refused", "synthetic_weights_only")
    if open_assistant is None or infer is None:
        fail("unavailable", "no_assistant_connected" if open_assistant is None else "no_runtime_connected")
    with workspace(FILES) as place, open_assistant(place) as assistant:
        arms = _without(compare(assistant, Models(infer, infer)), "answered_right", "with_a_wrong_claim", "claims_for_a_reader")
        return _document(assistant, "measured", weights="random", load_ms=rounded(load_ms), quality=None, arms=arms)
