"""What a workflow is asked, and the fixed cohort of records that it may use."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..assistant.specialists import ANSWERING
from ..core.canonical import sha256
from ..core.errors import fail
from ..core.jsre import js
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import utc_ms

Json = dict[str, Any]
SCHEMA = "dsi.workflow-request.v1"
MAX_COHORT = 64 * 1024 * 1024
#: A longer run needs the task engine and a lease.
MAX_STEP_MS = 600_000
_FIELDS = ("schema", "question", "specialist", "repo", "revision", "release", "as_of", "cohort", "calculation", "limits")
_REVISION, _NAME = js(r"^[0-9a-f]{40}$"), js(r"^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$")
_REPO = js(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}$")
_RELEASE = js(r"^(?:none|\d{1,15}:[0-9a-f]{64})$")


def _matches(pattern: Any, value: object) -> bool:
    return isinstance(value, str) and len(value) <= 200 and pattern.search(value) is not None


def check_common(r: Json) -> None:
    """The fields that each form of a request has."""
    if not isinstance(r["question"], str) or not r["question"].strip() or len(r["question"]) > 2000:
        fail("usage", "invalid_workflow_request", "question")
    if not _matches(_REPO, r["repo"]) or not _matches(_REVISION, r["revision"]) or not _matches(_RELEASE, r["release"]) or utc_ms(r["as_of"]) is None:
        fail("usage", "invalid_workflow_request", "repo, revision, release or as_of")
    t, m = r["calculation"], r["limits"]
    if not has_exactly(t, ["tool", "program_sha256"]) or not _matches(_NAME, t["tool"]) or not is_digest(t["program_sha256"]):
        fail("usage", "invalid_workflow_request", "calculation")
    if not has_exactly(m, ["calculation_ms", "answer_ms"]) or not all(is_int(x, 1) and x <= MAX_STEP_MS for x in m.values()):
        fail("usage", "invalid_workflow_request", "limits")


def check_request(r: Any) -> Json:
    """The request when it is whole, or a usage error. Nothing has run yet, so there is no report about a malformed one."""
    if not has_exactly(r, _FIELDS) or r["schema"] != SCHEMA:
        fail("usage", "invalid_workflow_request")
    check_common(r)
    c = r["cohort"]
    if r["specialist"] not in ANSWERING:
        fail("usage", "invalid_workflow_request", "specialist")
    if not has_exactly(c, ["data", "network", "sha256", "max_age_ms"]) or not _matches(_NAME, c["network"]) or not is_digest(c["sha256"]):
        fail("usage", "invalid_workflow_request", "cohort")
    if not is_int(c["max_age_ms"], 1) or not isinstance(c["data"], str):
        fail("usage", "invalid_workflow_request", "cohort")
    return r


@dataclass(frozen=True)
class Cohort:
    """The records of one network until one moment, byte for byte."""

    data: bytes
    sha256: str
    network: str
    start: str
    end: str
    records: int
    newest_known_at: str

    def shown(self) -> Json:
        return {k: getattr(self, k) for k in ("sha256", "network", "start", "end", "records", "newest_known_at")}


def _time(v: object) -> int:
    ms = utc_ms(v)
    if ms is None:
        fail("refused", "cohort_malformed")
    return ms


def check_cohort(data: bytes, r: Json) -> Cohort:
    """Refuses records that the question must not see: other bytes, another network, later knowledge, or none that is recent."""
    c, as_of = r["cohort"], _time(r["as_of"])
    # Nothing here can check the rights to a real data set, so none is used.
    if c["data"] != "synthetic":
        fail("refused", "cohort_rights_not_checked")
    if len(data) > MAX_COHORT:
        fail("refused", "cohort_too_large")
    if sha256(data) != c["sha256"]:
        fail("drift", "cohort_changed")
    tape = parse(data)
    if isinstance(tape, dict) and "labels" in tape:
        # Labels say what the right answer is.
        fail("refused", "cohort_has_answers")
    if not has_exactly(tape, ["start", "end", "calibration", "records"]) or not has_exactly(tape["calibration"], ["from", "to"]):
        fail("refused", "cohort_malformed")
    records = tape["records"]
    if not isinstance(records, list) or not all(isinstance(x, dict) for x in records):
        fail("refused", "cohort_malformed")
    if not records:
        fail("refused", "cohort_empty")
    if any(x.get("network") != c["network"] for x in records):
        fail("refused", "cohort_of_another_network")
    if _time(tape["end"]) > as_of or any(_time(x.get(k)) > as_of for x in records for k in ("effective_at", "collected_at", "first_known_at")):
        fail("refused", "cohort_after_as_of")
    # Only readings count: a head of the chain does not make an old level recent. The age is that of the fact, not of its delivery.
    readings = [x for x in records if x.get("type") == "observation"]
    if not readings or as_of - max(_time(x["effective_at"]) for x in readings) > c["max_age_ms"] or as_of - _time(tape["end"]) > c["max_age_ms"]:
        fail("refused", "cohort_stale")
    newest = max((x["first_known_at"] for x in records), key=_time)
    return Cohort(data, c["sha256"], c["network"], tape["start"], tape["end"], len(records), newest)
