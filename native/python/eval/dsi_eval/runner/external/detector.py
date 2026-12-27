"""The door to an anomaly classifier. It belongs to another session (#50), so it runs as a local process.

Request, one JSON line:  {"schema": "dsi.anomaly-request/1", "estimator": "mad", "scenario": <the tape>}
Answer, one document:    {"digest": <sha256>, "events": [{"kind": "verdict", "subject", "at", "category"}, ...]}

The classifier receives the tape only. It never sees a label, a stretch with a special rule, or the name of the family.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from ...core.canonical import digest, is_digest, seal
from ...core.times import contract_ms
from ..process import ProcessFailure, call_json
from .expected import Exam
from .scoring import score_tape
from .tape import Case, Record

TIMEOUT_S = 60.0
MAX_OUTPUT = 16 << 20


class Detector(Protocol):
    """Reads one tape and answers {digest, events}. It raises `ProcessFailure` when it cannot."""

    def __call__(self, tape: Record) -> Mapping[str, Any]: ...


def process_detector(command: Sequence[str], *, timeout_s: float = TIMEOUT_S) -> Detector:
    def detect(tape: Record) -> Mapping[str, Any]:
        request = {"schema": "dsi.anomaly-request/1", "estimator": "mad", "scenario": tape}
        answer: Mapping[str, Any] = call_json(command, request, timeout_s=timeout_s, max_output=MAX_OUTPUT)
        return answer

    return detect


def _verdicts(answer: Any) -> list[Mapping[str, Any]]:
    """The verdicts of an answer. A malformed answer is a failure and never counts as silence."""
    if not isinstance(answer, Mapping) or not is_digest(answer.get("digest")) or not isinstance(answer.get("events"), list):
        raise ProcessFailure("tool_output")
    out = []
    for event in answer["events"]:
        if not isinstance(event, Mapping) or not isinstance(event.get("kind"), str):
            raise ProcessFailure("tool_output")
        if event["kind"] != "verdict":
            continue
        if not all(isinstance(event.get(k), str) for k in ("subject", "at", "category")) or contract_ms(event["at"]) is None:
            raise ProcessFailure("tool_output")
        out.append(event)
    return out


def score_set(
    *, cases: Sequence[Case], build: Callable[[Case], Exam], summarize: Callable[[list[Record]], Record], detector: Detector | None, subject: str = "src/domain/anomalies"
) -> Record:
    """Scores one classifier on one frozen set. Without a classifier, or when one tape fails, there is no score at all."""
    if detector is None:
        return {"schema": "dsi.external-score/1", "subject": subject, "state": "unavailable", "reason": "detector_not_connected"}
    rows: list[Record] = []
    outputs: list[Any] = []
    digests: list[str] = []
    for case in cases:
        exam = build(case)
        digests.append(exam.digest())
        try:
            answer = detector(exam.tape)
            verdicts = _verdicts(answer)
        except ProcessFailure as failure:
            return {"schema": "dsi.external-score/1", "subject": subject, "state": "failed", "reason": failure.code, "scored_tapes": len(rows), "tapes": len(cases)}
        outputs.append(answer["digest"])
        rows.append({"family": case.family, "seed": case.seed, "score": score_tape(exam.record(), verdicts)})
    return seal({"schema": "dsi.external-score/1", "subject": subject, "set_digest": digest(digests), "output_digest": digest(outputs), **summarize(rows)})
