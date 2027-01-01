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
from .qualification import evidence_problem as evidence_problem

OPERATIONS = {"admission": "model_admit", "qualification": "model_qualify"}
PURPOSES = {"admission": "local_trial", "qualification": "specialist_qualification"}
#: Answers to: does this request still stand? None means yes, and anything else is the reason.
Standing = Callable[[Json], str | None]


def no_authority(_: Json) -> str:
    return "authority_unavailable"


def subject_problem(kind: str, record: Mapping[str, Any]) -> str | None:
    """The request has to be about exactly this statement. The authority is asked only after that."""
    d, r = digest(record["statement"]), record["request"]
    same = r["operation"] == OPERATIONS[kind] and r["purpose"] == PURPOSES[kind] and r["input_digest"] == d and r["subject"]["digest"] == d
    return None if same else "not_signed_for_this_statement"


class ModelDecisions:
    """The requests for `model_admit` and `model_qualify`. `standing` is the port that the registry asks."""

    def __init__(self, service: AuthorityService) -> None:
        self._service = service

    def standing(self, request: Json) -> str:
        """The installed authority only enables test principals. Ledger success is rehearsal evidence."""
        return self._service.standing(request) or "test_authority_only"

    @staticmethod
    def request_for(kind: str, statement: Json, context: Mapping[str, Any], authors: Sequence[str], *, receipts: Sequence[Any] = ()) -> Json:
        """authors: the registered names of everybody who made the profile or ran the evaluation. None of them can sign."""
        if not authors:
            refuse("authors_missing")
        check(kind, statement)
        if context.get("purpose") != PURPOSES[kind]:
            refuse("wrong_purpose")
        if kind == "qualification" and (why := evidence_problem(statement, receipts)) is not None:
            refuse(why)
        return request_of(OPERATIONS[kind], "models", context, statement, authors)

    def record(
        self, kind: str, statement: Json, envelope: Any, context: Mapping[str, Any], authors: Sequence[str], *, receipts: Sequence[Any] = (),
    ) -> Json:
        """Uses one signed decision. The record of the authority is the whole effect.

        A person then adds {statement, request} to the catalogue. No program does that, so nothing promotes itself.
        """
        request = self.request_for(kind, statement, context, authors, receipts=receipts)

        def perform(visit: Visit) -> Json:
            visit.authenticate(envelope, statement)
            return {"statement": digest(statement)}

        return {**run(self._service, request, envelope, perform=perform, probe=lambda _: "not_done"), "request": request, "synthetic": True}


def unconnected(command: str, value: Json) -> NoReturn:
    fail("unavailable", "authority_unavailable")


