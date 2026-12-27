"""The four comparison arms as compositions of members that a caller passes in.

No model, runtime or index is included. Without them the arm is unrun, and never a stub result.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..core.canonical import digest
from ..protocol.values import get
from .process import UnreadableReply
from .run import Aborted, Arm, Context, Json


@dataclass(frozen=True)
class Reply:
    """`usage` holds tokens_in, tokens_out, cost_usd and peak_bytes. A field that is missing or None is unknown."""

    output: Any
    usage: Mapping[str, Any] | None


@dataclass(frozen=True)
class Member:
    """One part of an arm. `logs_actions` promises to report every action through `context.act`.

    `synthetic` False says that this is a real part. True, or None for not stated, makes the arm a test double.
    """

    id: str
    version: str
    call: Callable[[Json, Context], Reply]
    logs_actions: bool = False
    synthetic: bool | None = None


def _use(member: Member, request: Json, context: Context) -> Any:
    if context.cancelled.is_set():
        raise Aborted("aborted")
    context.meter.begin()
    reply = member.call(request, context)
    context.meter.end(reply.usage)
    if isinstance(reply.output, UnreadableReply):
        raise reply.output
    return reply.output


def _config(*parts: Any) -> str:
    return digest([[p.id, p.version] if isinstance(p, Member) else p for p in parts])


def _logged(*members: Member) -> bool:
    return all(m.logs_actions is True for m in members)


def unavailable(arm: str, kind: str, reason: str) -> Arm:
    return Arm(arm, kind, unavailable=reason)


def _floor(arm: str, config: str, answer: Callable[[Json, Context], Any]) -> Arm:
    return Arm(arm, "deterministic", evidence="measured", logs_actions=True, no_members=True, config_digest=config, answer=answer)


def always_abstain(reason: str) -> Arm:
    """Floor: never answers. Its passes are the tasks where abstaining is right for the stated reason."""
    return _floor(f"abstain-{reason.replace('_', '-')}", _config("always-abstain/1", reason), lambda _task, _context: {"abstain": reason})


def _empty(form: str) -> Any:
    if form.endswith("[]"):
        return []
    if form.startswith("object"):
        return {}
    places = re.fullmatch(r"decimal\(([0-9]+)\)", form)
    if places:
        return "0." + "0" * int(places[1]) if int(places[1]) else "0"
    return {"boolean": False, "integer": 0, "integer-string": "0"}.get(form, "")


def empty_answer() -> Arm:
    """Floor: an empty value of each requested type."""

    def answer(task: Json, _context: Context) -> Json:
        return {"files": {}} if task["response"].get("files") else {"answer": {k: _empty(v) for k, v in task["response"].items()}}

    return _floor("empty-answer", _config("empty-answer/1"), answer)


def deterministic(arm: str, tool: Member, evidence: str) -> Arm:
    return Arm(arm, "deterministic", evidence=evidence, logs_actions=_logged(tool), config_digest=_config(tool), answer=lambda t, c: _use(tool, t, c))


def local_model(arm: str, model: Member, evidence: str) -> Arm:
    return Arm(arm, "local-model", evidence=evidence, logs_actions=_logged(model), config_digest=_config(model), answer=lambda t, c: _use(model, t, c))


def retrieval(arm: str, index: Member, model: Member, evidence: str, corpus: Mapping[str, Any] | None = None) -> Arm:
    """corpus: {scan, corpora}, the texts that the index was built from and the sealed scan of exactly those texts."""

    def answer(task: Json, context: Context) -> Any:
        found = _use(index, {"id": task["id"], "prompt": task["prompt"]}, context)
        return _use(model, {**task, "context": found}, context)

    config = _config(index, model, get(corpus, "scan", "digest"))
    return Arm(arm, "retrieval", evidence=evidence, logs_actions=_logged(index, model), config_digest=config, corpus=corpus, answer=answer)


def specialists(arm: str, *, router: Member, members: Mapping[str, Member], reviewer: Member, evidence: str) -> Arm:
    """A router names one role for the task, that member drafts, and a different member reviews.

    A refused draft goes back once. All calls share one meter, so this arm has no larger budget than the others.
    """
    if any(m.id == reviewer.id for m in members.values()):
        raise TypeError("the reviewer must differ from every author")

    def answer(task: Json, context: Context) -> Any:
        role = _use(router, {"id": task["id"], "kind": task["kind"], "category": task["category"]}, context)
        author = members.get(role) if isinstance(role, str) else None
        if author is None:
            return {"abstain": "no_specialist"}
        request = task
        for _ in range(2):
            draft = _use(author, request, context)
            verdict = _use(reviewer, {"task": task, "draft": draft}, context)
            if get(verdict, "ok") is True:
                return draft
            request = {**task, "review": get(verdict, "notes")}
        return {"abstain": "review_failed"}

    parts = [x for pair in members.items() for x in pair]
    return Arm(arm, "specialists", evidence=evidence, logs_actions=_logged(router, reviewer, *members.values()), config_digest=_config(router, *parts, reviewer), answer=answer)
