"""One adapter for each service that needs a person's approval. Each builds the request from the service's own facts.

The rules of the services still run. context is {purpose, actor, task_id, issue, repo, revision}: what the work runs under.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail, refuse
from ..knowledge.release.admissions import AdmissionLog, logged_admission
from ..knowledge.release.record import check_grant
from ..memory.admission import experience_subject
from ..memory.standing import Standing
from ..memory.store import Memory
from ..research.queue import ResearchQueue, closure_subject
from ..routing.hosted import Hosted, consent_subject
from .operation import Visit, run
from .service import AuthorityService, Json

Authenticate = Callable[[Any, Json], Json]


def request_of(operation: str, audience: str, context: Mapping[str, Any], subject: Any, authors: Sequence[str], kind: str = "evidence") -> Json:
    """The request that a person signs. authors: the registered names of everyone who made or granted the material."""
    d = digest(subject)
    return {
        "operation": operation, "audience": audience, **context, "input_digest": d, "patch_digest": None, "subject": {"kind": kind, "digest": d},
        "authors": list(authors),
    }


class _Door:
    """Lets a decision through only during one call of one thread, and only the one that the authority has just accepted."""

    def __init__(self, purpose: str) -> None:
        self._purpose, self._here = purpose, threading.local()

    def authenticate(self, envelope: Any, asked: Json) -> Json:
        visit: Visit | None = getattr(self._here, "visit", None)
        if visit is None:
            refuse("authenticator_context_missing")
        if asked["purpose"] != self._purpose:
            refuse("envelope_not_authorized")
        return visit.authenticate(envelope, asked["subject"])

    def within(self, visit: Visit, act: Callable[[], Any]) -> Any:
        self._here.visit = visit
        try:
            return act()
        finally:
            self._here.visit = None


class KnowledgeAdmission:
    """Admits candidates into the private admission log. given: see LoggedAdmission. It also holds context and authors.

    ready(given) can name a reason to refuse, such as Rights.problem(). It is asked before the decision is used and again
    right before the effect.
    """

    def __init__(self, service: AuthorityService, log: AdmissionLog, *, ready: Callable[[Mapping[str, Any]], str | None] = lambda _: None) -> None:
        self._service, self._log, self._ready, self._door = service, logged_admission(log), ready, _Door("knowledge_admit")

    def request_for(self, given: Mapping[str, Any]) -> Json:
        return request_of("knowledge_admit", "knowledge", given["context"], self._log.subject_of(given), self._log.authors_of(given))

    def admit(self, given: Mapping[str, Any], envelope: Any) -> Json:
        why = self._ready(given)
        if why is not None:
            return {"status": "refused", "code": why}

        def perform(visit: Visit) -> Json:
            now = self._ready(given)
            if now is not None:
                refuse(now)
            return self._door.within(visit, lambda: self._log.admit({**given, "decision": envelope, "authenticate": self._door.authenticate}))

        return run(self._service, self.request_for(given), envelope, perform=perform, probe=lambda _: self._log.probe(given))


class MemoryAdmission:
    """Admits experience through the authority. open(authenticate, standing) also connects later reads."""

    def __init__(self, service: AuthorityService, open: Callable[[Authenticate, Standing], Memory]) -> None:
        self._service, self._door = service, _Door("experience_admit")
        self.memory = open(self._door.authenticate, service.reference_standing)

    @staticmethod
    def request_for(*, experience: Json, receipts: Sequence[Json], context: Mapping[str, Any], authors: Sequence[str]) -> Json:
        return request_of("experience_admit", "memory", context, experience_subject(experience, receipts), authors)

    def admit(self, envelope: Any, *, experience: Json, receipts: Sequence[Json], context: Mapping[str, Any], authors: Sequence[str], at: str) -> Json:
        request = self.request_for(experience=experience, receipts=receipts, context=context, authors=authors)

        def perform(visit: Visit) -> Json:
            reference = {"request": request, "attempt": visit.ticket["attempt"]}
            return self._door.within(visit, lambda: self.memory.admit(experience=experience, receipts=receipts, decision=envelope, at=at, authority=reference))

        def probe(visit: Visit) -> str:
            return "done" if self.memory.recorded_decision(id=experience["id"], decision_digest=digest(visit.decision)) else "not_done"

        return _still_done(self._service, request, run(self._service, request, envelope, perform=perform, probe=probe))


class Rights:
    """Rights grants. The reviewer whom a grant names has to sign it, and it holds until somebody withdraws that.

    person_of(name) gives the registered name of a person, or None.
    """

    def __init__(self, service: AuthorityService, person_of: Callable[[str], str | None]) -> None:
        self._service, self._person_of = service, person_of

    def _registered(self, name: str) -> str:
        id = self._person_of(name)
        return refuse("person_not_registered") if id is None else id

    def request_for(self, grant: Json, context: Mapping[str, Any]) -> Json:
        return request_of("rights_grant", "knowledge", context, check_grant(grant), [self._registered(grant["granted_by"])])

    def grant(self, grant: Json, envelope: Any, context: Mapping[str, Any]) -> Json:
        """Keep the request of the answer beside the grant. It leads to the record and proves nothing by itself."""
        request, reviewer = self.request_for(grant, context), self._registered(grant["reviewer"])

        def perform(visit: Visit) -> Json:
            decision = visit.authenticate(envelope, grant)
            if decision["decided_by"]["id"] != reviewer:
                refuse("signer_is_not_the_named_reviewer")
            return {"grant": request["input_digest"]}

        # The record of the authority is the whole effect.
        return {**run(self._service, request, envelope, perform=perform, probe=lambda _: "not_done"), "request": request}

    def problem(self, grant: Json, request: Any) -> str | None:
        """None when this exact grant was signed and still stands."""
        d = digest(grant)
        if not isinstance(request, dict) or request.get("operation") != "rights_grant" or request.get("input_digest") != d:
            return "grant_not_signed"
        if request.get("subject") != {"kind": "evidence", "digest": d}:
            return "grant_not_signed"
        why = self._service.standing(request)
        return "grant_not_signed" if why == "not_recorded" else why


class GapClosure:
    """Closes research gaps. open(authenticate, standing) connects writes and reads to the authority.

    authors_of(gap, record_ids) names everyone who made the records that are meant to answer the gap.
    """

    def __init__(
        self, service: AuthorityService, open: Callable[[Authenticate, Standing], ResearchQueue], authors_of: Callable[[Json, Sequence[str]], Sequence[str]],
    ) -> None:
        self._service, self._authors_of, self._door = service, authors_of, _Door("gap_close")
        self.queue = open(self._door.authenticate, service.reference_standing)

    def _items(self, at: str, *statuses: str) -> list[Json]:
        return [i for s in statuses for i in self.queue.list(at=at, status=s)]

    def request_for(self, *, gap_id: str, record_ids: Sequence[str], context: Mapping[str, Any], at: str) -> Json:
        # A closed gap keeps its request, so a repeated delivery finds the record instead of an error.
        gap = next((i["gap"] for i in self._items(at, "open", "covered", "closed") if i["gap"]["id"] == gap_id), None)
        if gap is None:
            refuse("gap_not_open")
        return request_of("gap_close", "research", context, closure_subject(gap, record_ids), self._authors_of(gap, record_ids))

    def close(self, envelope: Any, *, gap_id: str, record_ids: list[str], context: Mapping[str, Any], at: str) -> Json:
        request = self.request_for(gap_id=gap_id, record_ids=record_ids, context=context, at=at)

        def perform(visit: Visit) -> Json:
            reference = {"request": request, "attempt": visit.ticket["attempt"]}
            self._door.within(visit, lambda: self.queue.close(gap_id=gap_id, record_ids=record_ids, decision=envelope, at=at, authority=reference))
            return {"closed": gap_id}

        def probe(visit: Visit) -> str:
            return "done" if self.queue.recorded_close(gap_id=gap_id, decision_digest=digest(visit.decision)) else "not_done"

        return _still_done(self._service, request, run(self._service, request, envelope, perform=perform, probe=probe))


def _still_done(service: AuthorityService, request: Json, result: Json) -> Json:
    if result["status"] == "already_done" and (why := service.standing(request)) is not None:
        return {**result, "status": "refused", "code": why}
    return result


def _in_a_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


class _OneCall:
    """The transport as the hosted service sees it. It carries one call during HostedGate.send(), and nothing outside of it."""

    def __init__(self, transport: Any, here: threading.local) -> None:
        self._transport, self._here = transport, here
        self.stub = getattr(transport, "stub", None) is True

    def send(self, **x: Any) -> Any:
        used = getattr(self._here, "used", None)
        if used is None:
            refuse("authenticator_context_missing")
        if used:
            refuse("consent_already_used")
        # Before the call: if it fails, nobody knows whether the data left.
        self._here.used = True
        return self._transport.send(**x)


class HostedGate:
    """The hosted fallback stub. The authority remembers that a consent was used, also after a restart.

    open(guard) returns create_hosted(transport=guard(stub), ...). The guard takes only a stub, as the service itself does, so
    nothing leaves this machine. send() starts its own event loop: call it from a thread that runs none.
    """

    def __init__(self, service: AuthorityService, open: Callable[[Callable[[Any], Any]], Hosted]) -> None:
        self._service, self._here = service, threading.local()
        self.hosted = open(lambda transport: _OneCall(transport, self._here))

    def request_for(self, transfer: Json, *, context: Mapping[str, Any], authors: Sequence[str]) -> Json:
        return request_of("hosted_send", "hosted", context, consent_subject(**transfer), authors, kind="permission")

    def send(self, transfer: Json, envelope: Any, *, context: Mapping[str, Any], authors: Sequence[str], at: str, **options: Any) -> Json:
        """options: see Hosted.send(). A timeout ends as "unknown", and a new approval for the same transfer does not repeat it."""
        # Found before the decision is used.
        if _in_a_loop():
            fail("usage", "event_loop_running")
        reached = False

        def perform(visit: Visit) -> Json:
            nonlocal reached
            # Outside the time limit of the transfer, and with only local checks before the transport is called.
            decision = visit.authenticate(envelope, consent_subject(**transfer))
            self._here.used = False
            try:
                r = asyncio.run(self.hosted.send(transfer, **{**options, "decision": decision, "at": at}))
            finally:
                reached, self._here.used = self._here.used, None
            # A reply that broke its limits still means that the data left. Without a reply nobody knows.
            if r["ok"] is not True and (not r["sent"] or r["code"] in ("provider_timeout", "provider_unavailable")):
                refuse(r["code"])
            return r

        request = self.request_for(transfer, context=context, authors=authors)
        return run(self._service, request, envelope, perform=perform, probe=lambda _: "unknown" if reached else "not_done")
