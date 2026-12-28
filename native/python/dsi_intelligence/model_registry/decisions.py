"""What a person signs about a model, and whether that still stands.

Python never decides here. The Rust authority checks the signature, refuses an author who approves the own work, and keeps the
record. This module builds the exact request and asks. Without an authority every question ends as a refusal.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, NoReturn

from ..approvals.adapters import request_of
from ..approvals.operation import Visit, run
from ..approvals.service import AuthorityService
from ..core.canonical import digest
from ..core.errors import fail, refuse
from .documents import Json, check

OPERATIONS = {"admission": "model_admit", "qualification": "model_qualify"}
#: Answers to: does this request still stand? None means yes, and anything else is the reason.
Standing = Callable[[Json], str | None]


def no_authority(_: Json) -> str:
    return "authority_unavailable"


def subject_problem(kind: str, record: Mapping[str, Any]) -> str | None:
    """The request has to be about exactly this statement. The authority is asked only after that."""
    d, r = digest(record["statement"]), record["request"]
    same = r["operation"] == OPERATIONS[kind] and r["input_digest"] == d and r["subject"]["digest"] == d
    return None if same else "not_signed_for_this_statement"


def evidence_problem(statement: Json, receipts: Sequence[Any]) -> str | None:
    """Receipts that a qualification may rest on: real runs of this exact profile with a proven identity, and all of them.

    What the figures are worth is for the person who signs.
    """
    if {digest(r) for r in receipts} != set(statement["evidence"]):
        return "evidence_incomplete"
    for r in receipts:
        if not isinstance(r, dict) or r.get("profile") != statement["profile"]:
            return "evidence_of_other_profile"
        if r.get("synthetic") is not False:
            return "evidence_is_synthetic"
        if r.get("identity") != "verified":
            return "evidence_without_identity"
        if r.get("result") != "completed":
            return "evidence_not_completed"
    return None


class ModelDecisions:
    """The requests for `model_admit` and `model_qualify`. `standing` is the port that the registry asks."""

    def __init__(self, service: AuthorityService) -> None:
        self._service = service

    @property
    def standing(self) -> Standing:
        return self._service.standing

    @staticmethod
    def request_for(kind: str, statement: Json, context: Mapping[str, Any], authors: Sequence[str]) -> Json:
        """authors: the registered names of everybody who made the profile or ran the evaluation. None of them can sign."""
        if not authors:
            refuse("authors_missing")
        return request_of(OPERATIONS[kind], "models", context, check(kind, statement), authors)

    def record(self, kind: str, statement: Json, envelope: Any, context: Mapping[str, Any], authors: Sequence[str]) -> Json:
        """Uses one signed decision. The record of the authority is the whole effect.

        A person then adds {statement, request} to the catalogue. No program does that, so nothing promotes itself.
        """
        request = self.request_for(kind, statement, context, authors)

        def perform(visit: Visit) -> Json:
            visit.authenticate(envelope, statement)
            return {"statement": request["input_digest"]}

        return {**run(self._service, request, envelope, perform=perform, probe=lambda _: "not_done"), "request": request}


def unconnected(command: str, value: Json) -> NoReturn:
    fail("unavailable", "authority_unavailable")


