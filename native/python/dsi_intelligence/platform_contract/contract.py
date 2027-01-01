"""The form of a request and a result, and the rules between their fields. The publisher and the consumer use the same checks."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from importlib.resources import files
from types import MappingProxyType
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend

from ..core.canonical import digest, sha256
from ..core.errors import DsiError, fail
from ..core.jsre import js
from ..core.times import utc_ms

Json = dict[str, Any]
COMMAND = "platform.report"
SPECIALIST_COMMAND = "platform.specialist"
SCHEMA: Json = json.loads(files(__package__).joinpath("contract.v1.json").read_text("utf-8"))
#: The parts that a kind of result has besides its evidence.
PARTS = MappingProxyType({
    "protocol_intelligence": ("statements", "incidents"), "explanation": ("statements",), "incident_report": ("incidents",), "evidence_report": (),
})
#: Every refusal, with the shared kind that sets the exit code and the status of a web answer.
REFUSALS = MappingProxyType({
    "invalid_platform_request": "usage", "unknown_command": "usage", "not_available": "refused", "authority_unavailable": "unavailable",
    "wrong_network": "drift", "revision_changed": "drift", "stale_report": "drift", "evidence_withdrawn": "drift", "source_unreadable": "unavailable",
})


def _pattern(_v: Any, pattern: str, instance: Any, _s: Any) -> Iterator[ValidationError]:
    # The stock check accepts a newline after the end.
    if isinstance(instance, str) and not js(pattern, "u").search(instance):
        yield ValidationError("pattern")


_Validator = extend(Draft202012Validator, {"pattern": _pattern})
_FORMS = {n: _Validator({"$schema": SCHEMA["$schema"], "$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{n}"}) for n in ("request", "result")}


def refuse_as(code: str) -> DsiError:
    return DsiError(REFUSALS[code], code)


def check_request(r: Any) -> Json:
    if not _FORMS["request"].is_valid(r):
        raise refuse_as("invalid_platform_request")
    return r


def _broken(r: Mapping[str, Any]) -> str | None:
    """The first rule between fields that does not hold."""
    as_of, issued, until = (utc_ms(r[k]) for k in ("as_of", "issued_at", "expires_at"))
    if as_of is None or issued is None or until is None or not as_of <= issued < until:
        return "result_times_impossible"
    if [r["statements"] is not None, r["incidents"] is not None] != [p in PARTS[r["kind"]] for p in ("statements", "incidents")]:
        return "result_of_another_kind"
    if (r["method"]["model"]["state"] == "none") != (r["method"]["model"]["digest"] is None):
        return "result_model_unclear"
    known = {e["id"]: e for e in r["evidence"]}
    if len(known) != len(r["evidence"]):
        return "result_evidence_repeated"
    computed = {i for i, e in known.items() if e["kind"] == "computation"}
    if not {x["evidence"] for x in (*(r["statements"] or ()), *(r["incidents"] or ()))} <= computed:
        return "result_cites_nothing"
    # A text that is not exactly the cited passage was written by somebody else.
    if any(sha256(s["text"]) != known[s["evidence"]]["content_digest"] for s in r["statements"] or ()):
        return "result_text_changed"
    return None


def check_result(r: Any) -> Json:
    if not _FORMS["result"].is_valid(r):
        fail("drift", "result_form_invalid")
    why = _broken(r)
    return fail("drift", why) if why else r


def digest_of_request(r: Mapping[str, Any]) -> str:
    return digest(r)
