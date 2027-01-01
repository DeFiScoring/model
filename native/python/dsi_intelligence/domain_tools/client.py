"""The client of `dsi-domain-tools serve`.

Rust asks the authority, calculates and writes the receipt. Nothing here can add, round or repair a number: every answer has one
exact form that belongs to its question and to the registered program, and anything else is a refusal.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..approvals.worker import read_private
from ..core.canonical import canonical, digest
from ..core.errors import EXIT, DsiError, fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.wire import MAX_LINE
from .calls import BOUND_CALL, Binding, Deployment, checked_call, exact_json, identifier
from .transport import MAX_DEADLINE_MS, Cancelled, Deadline, exchange

Json = dict[str, Any]
Ask = Callable[[str, Any, str | None, Deadline], Any]
TOOL = "domain-tools"
RECEIPT = "dsi.domain-receipt/1"
BOUND_RECEIPT = "dsi.domain-receipt/2"
MAX_CALLS = 64
_PLACES = ("program", "state", "anchor", "policy", "tools")
_SESSION = ("role", "actor", "purpose", "task_id", "session")
_RECEIPT = (
    "schema",
    "tool",
    "method",
    "as_of",
    "chain_id",
    "revision",
    "numeraire",
    "max_age_seconds",
    "basis",
    "evidence",
    "evidence_class",
    "call_digest",
    "input_digest",
    "state",
    "reason",
    "result_digest",
    "limitation",
)
#: What the receipt repeats from the question.
_SAME = ("as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest")
_METHOD = ("id", "version", "units", "rounding", "assumptions", "sources", "independent_reference")
_REASON = re.compile(r"[a-z][a-z0-9_]{0,79}")
_NO_WITHDRAWALS = "the tool is not told which sources were withdrawn"
_WITHDRAWALS_SUPPLIED = "only withdrawals supplied with the request are considered"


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


def _reason(reason: Any) -> bool:
    return isinstance(reason, str) and _REASON.fullmatch(reason) is not None


def _receipt_shape(question: Json, receipt: Json) -> bool:
    bound = question["schema"] == BOUND_CALL
    return has_exactly(receipt, (*_RECEIPT, "binding") if bound else _RECEIPT) and receipt["schema"] == (BOUND_RECEIPT if bound else RECEIPT)


def _method_for(question: Json, receipt: Json) -> bool:
    method = receipt["method"]
    return has_exactly(method, _METHOD) and (method["id"], method["version"]) == (question["method"], question["method_version"])


def _for_question(question: Json, receipt: Json) -> bool:
    keys = (*_SAME, "binding") if question["schema"] == BOUND_CALL else _SAME
    return receipt["call_digest"] == digest(question) and all(canonical(receipt[k]) == canonical(question[k]) for k in keys)


def _expected_method(entry: Json, question: Json, result: Any) -> Json:
    found = {key: entry[key] for key in _METHOD}
    chain = question["chain_id"]
    found["sources"] = [source for source in entry["sources"] if "network" not in source or source["network"] == chain]
    if (entry["id"], entry["version"]) == ("assurance.claim", "2") and result is not None:
        withdrawn = question["input"].get("withdrawn", [])
        completeness = result.get("completeness") if isinstance(result, dict) else None
        reported = isinstance(completeness, dict) and "withdrawn_evidence" in completeness
        if not isinstance(withdrawn, list) or bool(withdrawn) != reported:
            raise _odd("method_metadata")
        if reported:
            if not isinstance(completeness["withdrawn_evidence"], list) or found["assumptions"].count(_NO_WITHDRAWALS) != 1:
                raise _odd("method_metadata")
            found["assumptions"] = [_WITHDRAWALS_SUPPLIED if note == _NO_WITHDRAWALS else note for note in found["assumptions"]]
    return found


def _calculation(question: Json, a: Any, pin: Json, catalog: dict[tuple[str, str], Json]) -> Calculation:
    if not has_exactly(a, ["state", "reason", "result", "receipt", "receipt_digest"]) or not _receipt_shape(question, a["receipt"]):
        raise _odd("shape")
    try:
        a = exact_json(a)
    except DsiError:
        raise _odd("inexact_answer") from None
    r = a["receipt"]
    if digest(r) != a["receipt_digest"] or digest(a["result"]) != r["result_digest"]:
        raise _odd("digest")
    if not _for_question(question, r):
        raise _odd("another_question")
    if not _method_for(question, r):
        raise _odd("another_method")
    entry = catalog.get((question["method"], question["method_version"]))
    if entry is None or canonical(r["method"]) != canonical(_expected_method(entry, question, a["result"])):
        raise _odd("method_metadata")
    if r["tool"] != {"name": TOOL, **pin}:
        raise _odd("another_program")
    if question["schema"] == BOUND_CALL and (question["binding"]["engine"] != pin or question["binding"]["units"] != r["method"]["units"]):
        raise _odd("binding")
    assumed = any(e["basis"] == "assumed" for e in question["evidence"])
    if r["basis"] != ("scenario" if assumed else "observed") or r["evidence_class"] != "deterministic_calculation":
        raise _odd("basis")
    whole, no_number = a["state"] == "calculated", a["state"] == "abstained"
    reason_ok = a["reason"] is None if whole else _reason(a["reason"])
    if a["state"] not in ("calculated", "partial", "abstained") or not reason_ok or (a["result"] is None) != no_number or not isinstance(r["limitation"], str):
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
    _deadline_ms: int = 60_000
    _catalog_cache: Json = field(default_factory=dict, repr=False, compare=False)

    def methods(self, *, cancelled: Cancelled = None) -> Json:
        """The catalogue: each method with its units, assumptions and sources, and what is not supported."""
        out, _ = self._catalogue(Deadline.start(self._deadline_ms, cancelled))
        return deepcopy(out)

    def binding_for(self, method: str, version: str, *, deployment: Deployment | None = None, cancelled: Cancelled = None) -> Binding:
        """Pin a new version 2 call to the registered engine and the requested catalogue entry."""
        _, methods = self._catalogue(Deadline.start(self._deadline_ms, cancelled))
        if not identifier(method) or not identifier(version) or (method, version) not in methods:
            fail("usage", "method_unknown")
        return Binding(units=methods[(method, version)]["units"], engine_version=self._pin["version"], engine_digest=self._pin["digest"], deployment=deployment)

    def _catalogue(self, deadline: Deadline) -> tuple[Json, dict[tuple[str, str], Json]]:
        deadline.remaining_ms()
        if self._catalog_cache:
            return self._catalog_cache["raw"], self._catalog_cache["index"]
        out = self._ask("methods", {}, None, deadline)
        if not has_exactly(out, ["schema", "methods", "unsupported", "networks"]) or out["schema"] != "dsi.domain-methods/1":
            raise _odd("catalog")
        if not isinstance(out["methods"], list) or not out["methods"] or not isinstance(out["networks"], list) or not isinstance(out["unsupported"], dict):
            raise _odd("catalog")
        entries = {}
        for entry in out["methods"]:
            if not isinstance(entry, dict) or not all(k in entry for k in _METHOD) or not all(identifier(entry[k]) for k in ("id", "version")):
                raise _odd("catalog")
            key = (entry["id"], entry["version"])
            if key in entries or not isinstance(entry["sources"], list) or not all(isinstance(s, dict) for s in entry["sources"]):
                raise _odd("catalog")
            if not all(isinstance(entry[k], str) and entry[k].strip() for k in ("rounding", "units")):
                raise _odd("catalog")
            if not isinstance(entry["assumptions"], list) or not all(isinstance(a, str) for a in entry["assumptions"]):
                raise _odd("catalog")
            entries[key] = entry
        self._catalog_cache.update(raw=out, index=entries)
        return out, entries

    def calculate_all(self, calls: Sequence[Json], *, classification: str, cancelled: Cancelled = None) -> list[Calculation | DsiError]:
        """One answer for each question, in order. A refused question is an error in its place. A refusal by the authority raises.

        classification: public, internal or restricted, the highest of all inputs. Rust compares it with the role of the session.
        """
        if not 1 <= len(calls) <= MAX_CALLS:
            fail("usage", "too_many_calls" if calls else "call_required")
        if classification not in ("public", "internal", "restricted"):
            fail("usage", "classification_malformed")
        deadline = Deadline.start(self._deadline_ms, cancelled)
        prepared: list[Json] = []
        outcomes: list[DsiError | None] = []
        total = 0
        for original in calls:
            deadline.remaining_ms()
            try:
                question = checked_call(original)
            except DsiError as error:
                outcomes.append(error)
                continue
            prepared.append(question)
            outcomes.append(None)
            total += len(canonical(question).encode()) + 1
            if total > MAX_LINE:
                fail("usage", "message_too_large")
        if not prepared:
            deadline.remaining_ms()
            return [outcome for outcome in outcomes if outcome is not None]
        _, catalog = self._catalogue(deadline)
        s = self._session
        value = {
            "session": s["session"],
            "actor": {"id": s["actor"], "role": s["role"], "kind": "model"},
            "task_id": s["task_id"],
            "purpose": s["purpose"],
            "classification": classification,
            "calls": prepared,
        }
        revisions = {c["revision"] for c in prepared}
        out = self._ask("calculate", value, revisions.pop() if len(revisions) == 1 else None, deadline)
        if not has_exactly(out, ["answers", "authority"]) or not isinstance(out["answers"], list) or len(out["answers"]) != len(prepared):
            raise _odd("shape")
        authority = out["authority"]
        if (
            not has_exactly(authority, ("operation", "policy_digest", "decision"))
            or authority["operation"] != "domain_calculate"
            or not is_digest(authority["policy_digest"])
            or not isinstance(authority["decision"], dict)
            or authority["decision"].get("outcome") != "allow"
        ):
            raise _odd("authority")
        answers = iter(self._one(q, answer, catalog) for q, answer in zip(prepared, out["answers"], strict=True))
        verified = [next(answers) if outcome is None else outcome for outcome in outcomes]
        deadline.remaining_ms()
        return verified

    def _one(self, question: Json, a: Any, catalog: dict[tuple[str, str], Json]) -> Calculation | DsiError:
        if isinstance(a, dict) and a.keys() == {"error"}:
            e = a["error"]
            if not has_exactly(e, ["kind", "code"]) or not isinstance(e["kind"], str) or e["kind"] not in EXIT or e["kind"] == "ok" or not _reason(e["code"]):
                raise _odd("error")
            return DsiError(e["kind"], e["code"])
        return _calculation(question, a, self._pin, catalog)

    def calculate(self, question: Json, *, classification: str, cancelled: Cancelled = None) -> Calculation:
        """The answer to one question. A refused question raises, and an abstention is an answer without a number."""
        (a,) = self.calculate_all([question], classification=classification, cancelled=cancelled)
        if isinstance(a, DsiError):
            raise a
        return a

    def repeat(self, question: Json, receipt: Json, *, classification: str, cancelled: Cancelled = None) -> str:
        """Checks a receipt by calculating its question again. A receipt has no signature, so this is what makes it verifiable.

        `same`: the registered program gives this receipt, byte for byte. `same_result`: another program wrote the receipt, and the
        registered one gives the same result. `different`: another result. A receipt of another question or method is refused.
        """
        question = checked_call(question)
        if not _receipt_shape(question, receipt):
            fail("usage", "receipt_malformed")
        try:
            receipt = exact_json(receipt)
        except DsiError:
            fail("usage", "receipt_malformed")
        if not _for_question(question, receipt) or not _method_for(question, receipt):
            fail("refused", "receipt_of_another_question")
        tool = receipt["tool"]
        if not has_exactly(tool, ("name", "version", "digest")) or tool["name"] != TOOL or not identifier(tool["version"]) or not is_digest(tool["digest"]):
            fail("usage", "receipt_malformed")
        now = self.calculate(question, classification=classification, cancelled=cancelled)
        if digest(receipt) == now.receipt_digest:
            return "same"
        kept = ("state", "reason", "result_digest", "method", "evidence_class", "basis")
        other_program = receipt["tool"] != now.receipt["tool"]
        return "same_result" if question["schema"] != BOUND_CALL and other_program and all(receipt[k] == now.receipt[k] for k in kept) else "different"


def pinned(tools: Any) -> Json:
    """The version and digest that the operator registered for the program."""
    pin = tools.get(TOOL) if isinstance(tools, dict) else None
    if not has_exactly(pin, ["version", "digest"]) or not identifier(pin["version"]) or not is_digest(pin["digest"]):
        fail("refused", "tool_unpinned")
    return pin


def connect(file: str | Path, *, role: str, deadline_ms: int = 60_000) -> DomainTools:
    """Reads the private file of the operator: {program, state, anchor, policy, tools, sessions: [{role, actor, purpose, task_id, session}]}.

    It has the form of the file for `ask --authority`, and `program` is `dsi-domain-tools`. The paths are absolute, and never come
    from a message, a document or a model.
    """
    bad = "program, state, anchor, policy, tools and sessions, with absolute paths"
    if not is_int(deadline_ms, 1) or deadline_ms > MAX_DEADLINE_MS:
        fail("usage", "invalid_calculation_deadline")
    try:
        given = parse(read_private(Path(file)))
    except (ValueError, RecursionError):
        fail("usage", "bad_authority_file", bad)
    if not has_exactly(given, [*_PLACES, "sessions"]) or not all(
        isinstance(given[k], str) and os.path.isabs(given[k]) and "\0" not in given[k] for k in _PLACES
    ):
        fail("usage", "bad_authority_file", bad)
    sessions = given["sessions"] if isinstance(given["sessions"], list) else []
    if not all(has_exactly(s, _SESSION) and all(isinstance(s[k], str) and s[k] for k in _SESSION) for s in sessions):
        fail("usage", "bad_authority_file", bad)
    mine = [s for s in sessions if s["role"] == role]
    if len(mine) != 1:
        fail("refused", "session_missing_for_role")
    try:
        with Path(given["tools"]).open("rb") as source:
            raw = source.read(MAX_LINE + 1)
        if len(raw) > MAX_LINE:
            fail("usage", "input_too_large")
        pin = pinned(parse(raw))
    except (OSError, ValueError, RecursionError):
        fail("usage", "input_unreadable")
    argv = [given["program"], "serve", *(x for k in _PLACES[1:] for x in (f"--{k}", given[k]))]

    def ask(command: str, value: Any, revision: str | None, deadline: Deadline) -> Any:
        return exchange(argv, pin["digest"], command, value, revision, deadline)

    return DomainTools(ask, mine[0], pin, deadline_ms)
