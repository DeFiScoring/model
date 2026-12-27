"""One effect for one signed decision: begin, check, perform, find out what happened, record it."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..core.canonical import digest
from ..core.errors import DsiError, refuse
from .service import AuthorityService, Json

_REASON = re.compile(r"[a-z][a-z0-9_]{0,79}")
NOT_ASKED = "authentication_missing"


@dataclass
class Visit:
    """What the authority accepted. A service gets the decision only through authenticate()."""

    service: AuthorityService
    ticket: Json
    decision: Json
    envelope: str
    subject: str
    asked: bool = False

    def authenticate(self, envelope: Any, subject: Any) -> Json:
        """The decision, for exactly this envelope and subject. It asks the authority again, because this is just before the write."""
        if digest(envelope) != self.envelope or digest(subject) != self.subject:
            refuse("envelope_not_authorized")
        self.service.confirm(self.ticket)
        self.service.check(self.ticket)
        self.asked = True
        return self.decision


def _reason_of(e: Exception) -> str:
    """A code that is safe to record. The text of an exception can repeat private input."""
    code = getattr(e, "code", None)
    return code if isinstance(code, str) and _REASON.fullmatch(code) else "effect_failed"


def _outcome_of(probe: Callable[[Visit], Any], visit: Visit) -> str:
    try:
        found = probe(visit)
    except Exception:
        return "unknown"
    return found if found in ("done", "not_done") else "unknown"


def run(service: AuthorityService, request: Json, envelope: Any, *, perform: Callable[[Visit], Any], probe: Callable[[Visit], Any]) -> Json:
    """{status, code, op_key?, assurance?, result?}. status is "done" only when the effect ran and the authority recorded it.

    perform(visit) does the effect and has to call visit.authenticate(). probe(visit) looks into the store after a failure and
    says "done" or "not_done". Anything else counts as unknown, and then a person has to say how it ended.
    An interrupted process records nothing. Later, probe the store and call AuthorityService.reconcile().
    """
    try:
        begun = service.begin(request, envelope)
    except DsiError as e:
        # After a lost answer the decision can be used, but nothing was done with it.
        return {"status": "refused", "code": e.code}
    if begun["state"] != "started":
        return {"status": begun["state"], "code": None, "op_key": begun["op_key"]}
    ticket, accepted = begun["ticket"], begun["accepted"]
    base = {"op_key": ticket["op_key"], "assurance": accepted["assurance"]}
    visit = Visit(service, ticket, accepted["decision"], digest(envelope), request["input_digest"])

    def end(state: str, code: str | None, result: Any = None) -> Json:
        try:
            recorded = service.finish(ticket, state, result_digest=None if result is None else digest(result), code=code)
        except (DsiError, TypeError, ValueError):
            return {"status": "unknown", "code": "outcome_not_recorded", **base}
        if recorded != state:
            return {"status": recorded, "code": code or "recorded_otherwise", **base}
        return {"status": state, "code": code, **base, **({"result": result} if state == "done" and code is None else {})}

    try:
        service.check(ticket)
    except DsiError as e:
        return end("not_done", e.code)
    try:
        result = perform(visit)
        if not visit.asked:
            # The service took the material without checking who decided. That must not count as a signed admission.
            refuse(NOT_ASKED)
    except Exception as e:
        return end(_outcome_of(probe, visit), _reason_of(e))
    return end("done", None, result)
