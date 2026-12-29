"""The client of `dsi-authority serve host` (migration/security/authority/README.md).

Rust checks the signature, marks a decision as used and keeps the record. Nothing here can turn a missing, late or odd answer
into a yes: every answer has one exact form, and anything else is a refusal.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..core.canonical import loads
from ..core.contracts import problems
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.state import state_root
from ..core.wire import call

Json = dict[str, Any]
Ask = Callable[[str, Json], Any]
OUTCOMES = ("done", "not_done", "unknown")
_ENDED = {"already_done": {"op_key", "result_digest"}, "in_progress": {"op_key"}, "unknown": {"op_key"}}


def _odd() -> DsiError:
    return DsiError("unavailable", "authority_answer_malformed")


def _is_ticket(t: Any) -> bool:
    return has_exactly(t, ["op_key", "attempt", "token", "deadline"]) and is_digest(t["op_key"]) and isinstance(t["token"], str) and is_int(t["attempt"], 1)


def _is_accepted(a: Any, request: Json) -> bool:
    """The decision has to be an allow for the subject that was asked about. Rust checked it, and a mix-up must still not pass."""
    if not has_exactly(a, ["decision", "reviewer", "keyid", "assurance", "expires_at"]) or problems("decision", a["decision"]):
        return False
    d = a["decision"]
    return d["outcome"] == "allow" and d["subject"] == request["subject"] and d["decided_by"]["id"] == a["reviewer"] and isinstance(a["assurance"], str)


class AuthorityService:
    """Questions to the authority. ask(command, input) returns the output or raises DsiError."""

    def __init__(self, ask: Ask) -> None:
        self._ask = ask

    def begin(self, request: Json, envelope: Any) -> Json:
        """Uses the decision. {state: "started", ticket, accepted}, or {state: "already_done" | "in_progress" | "unknown", op_key}.

        asks=True tells the authority that confirm() must follow. Without it no effect is ever recorded as done.
        """
        out = self._ask("operation.begin", {"request": request, "envelope": envelope, "asks": True})
        state = out.get("state") if isinstance(out, dict) else None
        if state == "started" and has_exactly(out, ["state", "ticket", "accepted"]) and _is_ticket(out["ticket"]) and _is_accepted(out["accepted"], request):
            return out
        if isinstance(state, str) and state in _ENDED and out.keys() == {"state"} | _ENDED[state] and is_digest(out["op_key"]):
            return out
        raise _odd()

    def _yes(self, command: str, value: Json, answer: Json) -> None:
        out = self._ask(command, value)
        # 1 == True in Python, and it is not in JSON.
        if out != answer or any(v is not True for v in out.values()):
            raise _odd()

    def confirm(self, ticket: Json) -> None:
        """Says that the service has asked who decided. Raises when somebody has already recorded how the operation ended."""
        self._yes("operation.confirm", {"ticket": ticket}, {"confirmed": True})

    def check(self, ticket: Json) -> None:
        """Raises when the operation may not go on: a stop, a withdrawal, or its time is over. Ask right before the effect."""
        self._yes("operation.check", {"ticket": ticket}, {"active": True})

    def finish(self, ticket: Json, state: str, *, result_digest: str | None = None, code: str | None = None) -> str:
        """Records the outcome and returns the recorded one, which can be another one."""
        out = self._ask("operation.finish", {"ticket": ticket, "state": state, "result_digest": result_digest, "code": code})
        if not has_exactly(out, ["state"]) or out["state"] not in OUTCOMES:
            raise _odd()
        return out["state"]

    def outcome(self, request: Json) -> Json:
        """{op_key, state, attempt}. state is None when nobody has begun this operation."""
        out = self._ask("operation.outcome", {"request": request})
        good = has_exactly(out, ["op_key", "state", "attempt"]) and is_digest(out["op_key"])
        if not good or (out["state"] is None) != (out["attempt"] is None) or out["state"] not in (None, "started", *OUTCOMES):
            raise _odd()
        return out

    def reconcile(self, op_key: str, found: str, *, by: str) -> str | None:
        """After a crash: records what the store says. None means that the attempt still has time, so ask again later."""
        out = self._ask("operation.reconcile", {"op_key": op_key, "found": found, "by": by})
        if not has_exactly(out, ["state", "wait"]) or out["wait"] is not (out["state"] is None) or out["state"] not in (None, *OUTCOMES):
            raise _odd()
        return out["state"]

    def standing(self, request: Json) -> str | None:
        """None while the decision is recorded and nobody has withdrawn it, else the reason. The port of the release gate."""
        try:
            self._yes("operation.standing", {"request": request}, {"standing": True})
        except DsiError as e:
            return e.code
        return None

    def reference_standing(self, reference: Json) -> str | None:
        """Check the exact completed attempt. A later successful retry of the same request cannot bless an older effect."""
        request = reference["request"]
        try:
            outcome = self.outcome(request)
        except DsiError as e:
            return e.code
        if outcome["state"] != "done" or outcome["attempt"] != reference["attempt"]:
            return "decision_attempt_changed"
        return self.standing(request)


def connect(
    *, program: str | Path, state: str | Path, anchor: str | Path, policy: str | Path, tools: str | Path, deadline_ms: int = 10_000,
) -> AuthorityService:
    """Starts the installed `dsi-authority` once for each question. The host sets these paths. They never come from a message or a document."""
    places: Mapping[str, str | Path] = {"--state": state, "--anchor": anchor, "--policy": policy, "--tools": tools}
    if not all(Path(p).is_absolute() for p in (program, *places.values())):
        fail("usage", "authority_path_not_absolute")
    argv = [str(program), "serve", "host", *(str(x) for pair in places.items() for x in pair)]
    return AuthorityService(lambda command, value: call(argv, env={}, cwd="/", command=command, value=value, deadline_ms=deadline_ms))


def open_host_for_standing(profile: str) -> AuthorityService:
    """Use the operator's private authority-host file. The signer and worker tools are never invoked here."""
    path = state_root({"DSI_HOME": profile})
    try:
        value = loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        fail("usage", "bad_authority_file")
    keys = ("program", "state", "anchor", "policy", "tool_list")
    if not isinstance(value, dict) or value.get("schema") != "dsi.authority-host.v1" or not all(isinstance(value.get(k), str) for k in keys):
        fail("usage", "bad_authority_file")
    return connect(program=value["program"], state=value["state"], anchor=value["anchor"], policy=value["policy"], tools=value["tool_list"])
