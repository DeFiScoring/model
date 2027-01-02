"""The client of `dsi-domain-tools serve`.

Rust asks the authority, calculates and writes the receipt. Nothing here can add, round or repair a number: every answer has one
exact form that belongs to its question and to the registered program, and anything else is a refusal.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..approvals.worker import read_private
from ..core.canonical import digest, loads
from ..core.errors import EXIT, DsiError, fail
from ..core.kit import has_exactly, is_digest
from ..core.wire import call

Json = dict[str, Any]
Ask = Callable[[str, Any, str | None], Any]
TOOL = "domain-tools"
RECEIPT = "dsi.domain-receipt/1"
MAX_CALLS = 64
_PLACES = ("program", "state", "anchor", "policy", "tools")
_SESSION = ("role", "actor", "purpose", "task_id", "session")
_RECEIPT = (
    "schema", "tool", "method", "as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "basis", "evidence", "evidence_class", "call_digest",
    "input_digest", "state", "reason", "result_digest", "limitation",
)
#: What the receipt repeats from the question.
_SAME = ("as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest")


@dataclass(frozen=True)
class Calculation:
    """`calculated`, `partial` (a part, and `reason` says what is missing) or `abstained` (no number, and `reason` says why)."""

    state: str
    reason: str | None
    result: Any
    receipt: Json
    receipt_digest: str

    @property
    def ok(self) -> bool:
        return self.state == "calculated"

    @property
    def is_scenario(self) -> bool:
        """True when a part of the input was assumed and not observed."""
        return self.receipt["basis"] == "scenario"


def _odd(why: str) -> DsiError:
    return DsiError("unavailable", "calculation_answer_malformed", why)


def _calculation(question: Json, a: Any, pin: Json) -> Calculation:
    if not has_exactly(a, ["state", "reason", "result", "receipt", "receipt_digest"]) or not has_exactly(a["receipt"], _RECEIPT):
        raise _odd("shape")
    r = a["receipt"]
    if r["schema"] != RECEIPT or digest(r) != a["receipt_digest"] or digest(a["result"]) != r["result_digest"]:
        raise _odd("digest")
    if r["call_digest"] != digest(question) or any(r[k] != question[k] for k in _SAME):
        raise _odd("another_question")
    if not isinstance(r["method"], dict) or (r["method"].get("id"), r["method"].get("version")) != (question["method"], question["method_version"]):
        raise _odd("another_method")
    if r["tool"] != {"name": TOOL, **pin}:
        raise _odd("another_program")
    assumed = any(e["basis"] == "assumed" for e in question["evidence"])
    if r["basis"] != ("scenario" if assumed else "observed") or r["evidence_class"] != "deterministic_calculation":
        raise _odd("basis")
    whole, no_number = a["state"] == "calculated", a["state"] == "abstained"
    if a["state"] not in ("calculated", "partial", "abstained") or (a["reason"] is None) != whole or (a["result"] is None) != no_number:
        raise _odd("state")
    if (r["state"], r["reason"]) != (a["state"], a["reason"]):
        raise _odd("state")
    return Calculation(a["state"], a["reason"], a["result"], r, a["receipt_digest"])


@dataclass(frozen=True)
class DomainTools:
    """One session with the program. The token never appears in a text form of this object."""

    _ask: Ask = field(repr=False)
    _session: Json = field(repr=False)
    _pin: Json

    def methods(self) -> Json:
        """The catalogue: each method with its units, assumptions and sources, and what is not supported."""
        out = self._ask("methods", {}, None)
        if not has_exactly(out, ["schema", "methods", "unsupported", "networks"]) or out["schema"] != "dsi.domain-methods/1":
            raise _odd("catalog")
        return out

    def calculate_all(self, calls: Sequence[Json], *, classification: str) -> list[Calculation | DsiError]:
        """One answer for each question, in order. A refused question is an error in its place. A refusal by the authority raises.

        classification: public, internal or restricted, the highest of all inputs. Rust compares it with the role of the session.
        """
        if not 1 <= len(calls) <= MAX_CALLS:
            fail("usage", "too_many_calls" if calls else "call_required")
        s = self._session
        value = {
            "session": s["session"], "actor": {"id": s["actor"], "role": s["role"], "kind": "model"}, "task_id": s["task_id"], "purpose": s["purpose"],
            "classification": classification, "calls": list(calls),
        }
        revisions = {c.get("revision") for c in calls}
        out = self._ask("calculate", value, revisions.pop() if len(revisions) == 1 else None)
        if not has_exactly(out, ["answers", "authority"]) or not isinstance(out["answers"], list) or len(out["answers"]) != len(calls):
            raise _odd("shape")
        return [self._one(q, a) for q, a in zip(calls, out["answers"], strict=True)]

    def _one(self, question: Json, a: Any) -> Calculation | DsiError:
        if isinstance(a, dict) and a.keys() == {"error"}:
            e = a["error"]
            if not has_exactly(e, ["kind", "code"]) or e["kind"] not in EXIT or e["kind"] == "ok" or not isinstance(e["code"], str):
                raise _odd("error")
            return DsiError(e["kind"], e["code"])
        return _calculation(question, a, self._pin)

    def calculate(self, question: Json, *, classification: str) -> Calculation:
        """The answer to one question. A refused question raises, and an abstention is an answer without a number."""
        (a,) = self.calculate_all([question], classification=classification)
        if isinstance(a, DsiError):
            raise a
        return a

    def repeat(self, question: Json, receipt: Json, *, classification: str) -> str:
        """Checks a receipt by calculating its question again. A receipt has no signature, so this is what makes it verifiable.

        `same`: the registered program reproduces the receipt. `same_result`: only the build identity differs.
        `different`: at least one other field differs. A receipt of another question or method is refused.
        """
        if not has_exactly(receipt, _RECEIPT) or receipt["schema"] != RECEIPT:
            fail("usage", "receipt_malformed")
        tool = receipt["tool"]
        if not has_exactly(tool, ["name", "version", "digest"]) or tool["name"] != TOOL:
            fail("usage", "receipt_malformed")
        if not isinstance(tool["version"], str) or not tool["version"] or not is_digest(tool["digest"]):
            fail("usage", "receipt_malformed")
        method = receipt["method"]
        if receipt["call_digest"] != digest(question) or not isinstance(method, dict):
            fail("refused", "receipt_of_another_question")
        if (method.get("id"), method.get("version")) != (question.get("method"), question.get("method_version")):
            fail("refused", "receipt_of_another_question")

        now = self.calculate(question, classification=classification)
        if digest(receipt) == now.receipt_digest:
            return "same"
        restated = {**receipt, "tool": now.receipt["tool"]}
        return "same_result" if digest(restated) == now.receipt_digest else "different"


def pinned(tools: Any) -> Json:
    """The version and digest that the operator registered for the program."""
    pin = tools.get(TOOL) if isinstance(tools, dict) else None
    if not has_exactly(pin, ["version", "digest"]) or not isinstance(pin["version"], str) or not is_digest(pin["digest"]):
        fail("refused", "tool_unpinned")
    return pin


def connect(file: str | Path, *, role: str, deadline_ms: int = 60_000) -> DomainTools:
    """Reads the private file of the operator: {program, state, anchor, policy, tools, sessions: [{role, actor, purpose, task_id, session}]}.

    It has the form of the file for `ask --authority`, and `program` is `dsi-domain-tools`. The paths are absolute, and never come
    from a message, a document or a model.
    """
    bad = "program, state, anchor, policy, tools and sessions, with absolute paths"
    try:
        given = loads(read_private(Path(file)))
    except (ValueError, RecursionError):
        fail("usage", "bad_authority_file", bad)
    if not has_exactly(given, [*_PLACES, "sessions"]) or not all(isinstance(given[k], str) and os.path.isabs(given[k]) for k in _PLACES):
        fail("usage", "bad_authority_file", bad)
    sessions = given["sessions"] if isinstance(given["sessions"], list) else []
    if not all(has_exactly(s, _SESSION) and all(isinstance(s[k], str) and s[k] for k in _SESSION) for s in sessions):
        fail("usage", "bad_authority_file", bad)
    mine = [s for s in sessions if s["role"] == role]
    if len(mine) != 1:
        fail("refused", "session_missing_for_role")
    try:
        pin = pinned(loads(Path(given["tools"]).read_bytes()))
    except (OSError, ValueError, RecursionError):
        fail("usage", "input_unreadable")
    argv = [given["program"], "serve", *(x for k in _PLACES[1:] for x in (f"--{k}", given[k]))]

    def ask(command: str, value: Any, revision: str | None) -> Any:
        return call(argv, env={}, cwd="/", command=command, value=value, deadline_ms=deadline_ms, revision=revision)

    return DomainTools(ask, mine[0], pin)
