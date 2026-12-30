"""A copied registry state on files, to rehearse qualification, withdrawal and rollback. It is no registry (#210 owns that).

The statement has the form that the registry signs, `dsi.model-qualification.v1`. A person signs, and a verifier that the
caller gives says whether the signature stands. It is asked again at every question, so a withdrawn decision ends at once.
Without a valid statement for exactly this profile, task, scope and size the answer is `unqualified`.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.canonical import digest, indented, is_digest, loads, seal, sealed
from ..core.contracts import decision_allows
from ..core.errors import fail
from ..core.times import utc_ms
from ..protocol.holdout import is_identity
from ..protocol.record import IdentityOf, VerifyDecision, decider_problem, verified
from ..protocol.values import among, exactly, get, is_count, is_list, is_number, text

Json = dict[str, Any]
STATE, STATEMENT, ROLLBACK, PROFILE = "dsi.adaptation-state/1", "dsi.model-qualification.v1", "dsi.adaptation-rollback/1", "dsi.adaptation-profile/1"
SCOPE = {"max_classification": ("public", "internal", "restricted"), "risk_ceiling": ("low", "medium", "high")}
_STATEMENT = ("schema", "version", "profile", "task_kind", "scope", "max_context_tokens", "evidence", "measured", "issued_at", "expires_at")

# The limits of the registry. A statement that it would refuse must not get as far as a signature.
_WORD, MAX_EVIDENCE = re.compile("[a-z][a-z0-9_]{0,59}"), 64


def _word(value: Any) -> bool:
    return isinstance(value, str) and _WORD.fullmatch(value) is not None


def _figures(m: Any) -> bool:
    """Null is unknown, and never zero."""
    if not exactly(m, ("latency_ms_p95", "cost_per_accepted_micros")):
        return False
    latency, cost = m["latency_ms_p95"], m["cost_per_accepted_micros"]
    return (latency is None or (is_number(latency) and latency >= 0)) and (cost is None or is_count(cost))


def profile_of(folder: Path, *, name: str, sources: Sequence[str]) -> Json:
    """What a candidate is: its files as they are on disk now, and the data that it was made from."""
    entries = sorted(folder.rglob("*"))
    if folder.is_symlink() or any(p.is_symlink() for p in entries):
        fail("refused", "profile_files")
    files = {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in entries if p.is_file()}
    profile = {"schema": PROFILE, "id": name, "files": files, "sources": list(sources)}
    if not _profile_valid(profile):
        fail("refused", "profile_files")
    return profile


def _profile_valid(profile: Any) -> bool:
    return (
        exactly(profile, ("schema", "id", "files", "sources"))
        and profile["schema"] == PROFILE
        and text(profile["id"])
        and isinstance(profile["files"], Mapping)
        and bool(profile["files"])
        and all(text(k) and is_digest(v) for k, v in profile["files"].items())
        and is_list(profile["sources"])
        and all(map(is_digest, profile["sources"]))
    )


def scope_within(asked: Any, allowed: Any) -> bool:
    return (
        exactly(asked, SCOPE)
        and exactly(allowed, SCOPE)
        and all(among(asked[k], order) and among(allowed[k], order) and order.index(asked[k]) <= order.index(allowed[k]) for k, order in SCOPE.items())
    )


def statement_problems(s: Any) -> list[str]:
    if not exactly(s, _STATEMENT) or s["schema"] != STATEMENT:
        return ["statement_fields"]
    start, end = utc_ms(s["issued_at"]), utc_ms(s["expires_at"])
    ok = (
        is_count(s["version"], 1) and is_digest(s["profile"]) and _word(s["task_kind"]) and scope_within(s["scope"], s["scope"]) and is_count(s["max_context_tokens"], 1),
        is_list(s["evidence"]) and bool(s["evidence"]) and all(map(is_digest, s["evidence"])) and len(set(s["evidence"])) == len(s["evidence"]) <= MAX_EVIDENCE,
        _figures(s["measured"]),
        start is not None and end is not None and start < end,
    )
    return [code for good, code in zip(ok, ("statement_values", "statement_without_evidence", "statement_figures", "statement_dates"), strict=True) if not good]


@dataclass(frozen=True)
class Trust:
    """Who may decide. `authors` made, ran or evaluated the candidate, and none of them can sign."""

    authors: tuple[str, ...]
    verify: VerifyDecision | None = None
    identity_of: IdentityOf | None = None

    def refusal(self, decision: Any, subject: Json, now: str) -> str | None:
        if not self.authors or not all(map(is_identity, self.authors)):
            return "authors_unknown"
        allowed, why = decision_allows(decision, kind="human-approval", subject_kind="evidence", subject=subject, at=now)
        if not allowed:
            return f"decision_{why}"
        by = decision["decided_by"]
        if by["role"] != "human-owner":  # the contract already asks for a human
            return "decision_not_by_owner"
        return decider_problem(self.identity_of, by["id"], self.authors) or (None if verified(self.verify, decision) else "decision_unverified")


class State:
    """A chain of events. Every change is checked first and then written whole, so a crash leaves the old state."""

    def __init__(self, path: Path, events: list[Json]) -> None:
        self.path, self.events = path, events

    @classmethod
    def create(cls, path: Path) -> State:
        if path.exists():
            fail("refused", "file_exists")
        new = cls(path, [])
        new._write([])
        return new

    @classmethod
    def load(cls, path: Path, *, at_least: int = 0, known_head: str | None = None) -> State:
        """Check the minimum history length and the caller's last witnessed digest at that offset."""
        if not is_count(at_least) or (known_head is not None and (not at_least or not is_digest(known_head))):
            fail("usage", "state_anchor_invalid")
        value = loads(path.read_bytes())
        events = get(value, "events")
        if not exactly(value, ("schema", "events")) or value["schema"] != STATE or not is_list(events):
            fail("drift", "state_malformed")
        before = None
        for i, e in enumerate(events):
            if not sealed(e) or e.get("seq") != i or e.get("previous") != before:
                fail("drift", "state_changed")
            before = e["digest"]
        if len(events) < at_least:
            fail("drift", "state_is_older")
        if known_head is not None and events[at_least - 1]["digest"] != known_head:
            fail("drift", "state_changed")
        return cls(path, list(events))

    @property
    def head(self) -> str | None:
        return self.events[-1]["digest"] if self.events else None

    def _write(self, events: Sequence[Json]) -> None:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, prefix=".adaptation-", delete=False) as file:
                temporary = Path(file.name)
                file.write(indented({"schema": STATE, "events": events}) + "\n")
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _append(self, body: Json) -> None:
        events = [*self.events, seal({**body, "seq": len(self.events), "previous": self.head})]
        self._write(events)
        self.events = events

    # -- what is known ------------------------------------------------------------------------------------------------

    def withdrawn(self) -> set[str]:
        return {e["what"] for e in self.events if e["event"] == "withdrawn"}

    def _statements(self) -> list[Json]:
        return [e for e in self.events if e["event"] == "qualified"]

    def _used(self, decision: Any) -> bool:
        """One signature works once, and another decision under the same id does not count either."""
        return any(e["decision"]["id"] == get(decision, "id") for e in self.events if "decision" in e)

    def _active(self, task_kind: str) -> str | None:
        """The profile that the last signed step put in place for this kind of task."""
        event = self._activation(task_kind)
        return event["active"] if event is not None else None

    def _activation(self, task_kind: str) -> Json | None:
        return next((e for e in reversed(self.events) if e.get("task_kind") == task_kind and "active" in e), None)

    # -- steps --------------------------------------------------------------------------------------------------------

    def qualify(self, statement: Json, profile: Json, decision: Any, *, trust: Trust, now: str) -> str | None:
        """None when it was written, or the reason why nothing changed."""
        why = next(iter(statement_problems(statement)), None) or self._step_problem(statement, profile, now)
        why = why or ("decision_replayed" if self._used(decision) else trust.refusal(decision, statement, now))
        if why is None:
            kind = statement["task_kind"]
            self._append({"event": "qualified", "at": now, "task_kind": kind, "active": statement["profile"], "statement": statement, "profile": profile, "decision": decision})
        return why

    def _step_problem(self, statement: Json, profile: Json, now: str) -> str | None:
        if not _profile_valid(profile) or digest(profile) != statement["profile"]:
            return "profile_changed"
        if self._gone(profile, statement):
            return "withdrawn"
        if not _during(statement, now):
            return "statement_not_valid_now"
        same = [e["statement"]["version"] for e in self._statements() if e["statement"]["profile"] == statement["profile"] and e["task_kind"] == statement["task_kind"]]
        return "version_not_newer" if same and statement["version"] <= max(same) else None

    def withdraw(self, what: str, *, reason: str, now: str) -> None:
        """A source, profile or statement. It needs no signature, because it can only take something away."""
        if not is_digest(what) or not text(reason) or utc_ms(now) is None:
            raise TypeError("withdraw")
        self._append({"event": "withdrawn", "at": now, "what": what, "reason": reason})

    def rollback_request(self, task_kind: str, to: str) -> Json:
        """What a person signs. It names the exact state, so it cannot be used later on another one."""
        return {"schema": ROLLBACK, "task_kind": task_kind, "from": self._active(task_kind), "to": to, "state": self.head}

    def roll_back(self, request: Json, decision: Any, *, trust: Trust, now: str) -> str | None:
        if self._used(decision):
            return "decision_replayed"
        if not exactly(request, ("schema", "task_kind", "from", "to", "state")) or request != self.rollback_request(request["task_kind"], request["to"]):
            return "rollback_for_other_state"
        if request["from"] in (None, request["to"]):
            return "nothing_to_roll_back"
        target = self._newest(request["to"], request["task_kind"])
        why = "rollback_target_never_qualified" if target is None else self._standing_problem(target, trust, now)
        why = why or trust.refusal(decision, request, now)
        if why is None:
            self._append({"event": "rolled_back", "at": now, "task_kind": request["task_kind"], "active": request["to"], "request": request, "decision": decision})
        return why

    # -- questions ----------------------------------------------------------------------------------------------------

    def _newest(self, profile: str, task_kind: str) -> Json | None:
        mine = [e for e in self._statements() if e["statement"]["profile"] == profile and e["task_kind"] == task_kind]
        return max(mine, key=lambda e: e["statement"]["version"]) if mine else None

    def _gone(self, profile: Json, statement: Json) -> bool:
        return bool(self.withdrawn() & {digest(profile), digest(statement), *profile["sources"], *profile["files"].values()})

    def _standing_problem(self, event: Json, trust: Trust, now: str) -> str | None:
        """An old statement counts only while it is valid, nothing under it was withdrawn and its signature still stands."""
        if statement_problems(event["statement"]) or not _profile_valid(event["profile"]) or digest(event["profile"]) != event["statement"]["profile"]:
            return "qualification_changed"
        if self._gone(event["profile"], event["statement"]):
            return "withdrawn"
        if not _during(event["statement"], now):
            return "qualification_expired"
        return trust.refusal(event["decision"], event["statement"], now)

    def answer(self, profile: Any, *, task_kind: str, scope: Mapping[str, str], context_tokens: int, trust: Trust, now: str) -> Json:
        """Is exactly this profile, as it is now, qualified for this use? `active` says whether it is also the one in place.

        `simulated` is always true: this is a copy for rehearsals, and only the registry can say that a model is qualified.
        """
        event = self._newest(digest(profile), task_kind) if isinstance(profile, Mapping) else None
        if event is None:
            why: str | None = "not_qualified_for_task"
        else:
            why = self._standing_problem(event, trust, now)
            if why is None and not scope_within(scope, event["statement"]["scope"]):
                why = "outside_scope"
            if why is None and not (is_count(context_tokens, 1) and context_tokens <= event["statement"]["max_context_tokens"]):
                why = "context_over_qualification"
        activation = self._activation(task_kind)
        active = event is not None and activation is not None and activation["active"] == event["statement"]["profile"]
        if why is None and active and activation is not None and activation["event"] == "rolled_back":
            request = activation.get("request")
            if (
                not isinstance(request, dict)
                or not exactly(request, ("schema", "task_kind", "from", "to", "state"))
                or request["schema"] != ROLLBACK
                or request["task_kind"] != task_kind
                or request["to"] != activation["active"]
                or request["state"] != activation["previous"]
            ):
                why = "rollback_changed"
            elif problem := trust.refusal(activation.get("decision"), request, now):
                why = f"rollback_{problem}"
        return {"status": "unqualified" if why else "qualified", "reason": why, "active": active and why is None, "simulated": True}


def _during(statement: Json, now: str) -> bool:
    at, start, end = utc_ms(now), utc_ms(statement["issued_at"]), utc_ms(statement["expires_at"])
    return at is not None and start is not None and end is not None and start <= at < end
