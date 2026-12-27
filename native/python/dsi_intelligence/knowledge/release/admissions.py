"""The private log of admissions: which record was admitted by which decision, and under which context.

The release gate reads it to ask the authority about each record. An entry proves nothing by itself.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ...core.canonical import digest
from ...core.errors import refuse
from ...core.journal import Journal
from .record import admission_subject, admit, check_record, record_id, subject_of_record


def _subject(given: Mapping[str, Any]) -> dict[str, Any]:
    return admission_subject(candidate=given["candidate"], grant=given["grant"], framing=given["framing"])


def _old_subject(given: Mapping[str, Any]) -> dict[str, Any]:
    """The subject of version 1. It did not cover family, original IDs and the instruction warning.

    It is only used to recognise an old decision.
    """
    kept = ("candidate_id", "citation", "passage_digest", "source_state", "access_class", "lineage")
    c = given["candidate"]
    return {"schema": "dsi.admission-subject.v1", **{k: c[k] for k in kept}, "grant": digest(given["grant"]), "framing": given["framing"]}


def decision_version(decision: Any, given: Mapping[str, Any]) -> str | None:
    """Which subject a decision was made for: "v2", "v1" or None. given: {candidate, grant, framing}.

    A v1 decision admits nothing. A person has to see the added fields.
    """
    subject = decision.get("subject") if isinstance(decision, Mapping) else None
    made_for = subject.get("digest") if isinstance(subject, Mapping) else None
    if made_for == digest(_subject(given)):
        return "v2"
    return "v1" if made_for == digest(_old_subject(given)) else None


class AdmissionLog:
    def __init__(self, *, dir: str | Path, watermark: str | Path) -> None:
        self._journal = Journal(dir=dir, watermark=watermark)

    def entries(self) -> list[dict[str, Any]]:
        return [{**e, "decision_id": i} for i, e in enumerate(self._journal.entries(), 1)]

    def next(self) -> int:
        return len(self._journal.entries()) + 1

    def records(self) -> list[dict[str, Any]]:
        """Admitted records. A later admission of the same passage replaces the earlier one."""
        return list({e["record"]["record_id"]: e["record"] for e in self.entries()}.values())

    def port(self) -> Callable[[Any], dict[str, Any] | None]:
        """The admission_of() port of unproven_admissions(), from the log as it is now."""
        every = {(e["record"]["record_id"], e["record"]["data"]["decision_digest"]): e for e in self.entries()}

        def admission_of(record: Any) -> dict[str, Any] | None:
            e = every.get((record["record_id"], record["data"]["decision_digest"]))
            return {"context": e["context"], "decision_digest": e["record"]["data"]["decision_digest"], "decision_id": e["decision_id"]} if e else None

        return admission_of

    def has(self, given: Mapping[str, Any]) -> bool:
        """Whether this candidate, grant and framing are in the log."""
        i, subject = record_id(given["candidate"]), digest(_subject(given))
        return any(e["record"]["record_id"] == i and digest(subject_of_record(e["record"])) == subject for e in self.entries())

    def add(self, *, record: dict[str, Any], context: Mapping[str, Any]) -> None:
        check_record(record)

        def next_number(entries: list[Any]) -> bool:
            # The number of the decision is its position, so two writers cannot use one twice.
            return len(entries) + 1 == record["provenance"]["decision_id"] or refuse("admission_number_taken", "admit it again")

        self._journal.append({"type": "admission", "record": record, "context": dict(context)}, next_number)


def open_admission_log(*, dir: str | Path, watermark: str | Path) -> AdmissionLog:
    return AdmissionLog(dir=dir, watermark=watermark)


class LoggedAdmission:
    """What a service needs that runs an admission through the authority.

    A record is written down inside the effect of the ledger. After a crash, probe() finds out whether it was, so that
    the decision is not used for nothing. This log is for real admissions, so `simulated` in the input has no effect.

    given: the arguments of admit() without decision_id, and also `context` and `authors`, the registered names of the
    exporter and of who gave the grant.
    """

    operation = "knowledge_admit"
    _ARGUMENTS = ("candidate", "grant", "framing", "decision", "exclusion", "resolve", "current", "at")

    def __init__(self, log: AdmissionLog) -> None:
        self._log = log

    @staticmethod
    def subject_of(given: Mapping[str, Any]) -> dict[str, Any]:
        return _subject(given)

    @staticmethod
    def authors_of(given: Mapping[str, Any]) -> Any:
        return given["authors"]

    def admit(self, given: Mapping[str, Any]) -> dict[str, Any]:
        record = admit(
            **{k: given.get(k) for k in self._ARGUMENTS}, authenticate=given.get("authenticate"), principal=given.get("principal"),
            simulated=False, decision_id=self._log.next(),
        )
        self._log.add(record=record, context={**given["context"], "authors": given["authors"]})
        return record

    def probe(self, given: Mapping[str, Any]) -> str:
        return "done" if self._log.has(given) else "not_done"


def logged_admission(log: AdmissionLog) -> LoggedAdmission:
    return LoggedAdmission(log)
