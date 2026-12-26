"""The messages and their checks. A message is data. It proves nothing about who sent it and it authorizes nothing."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ..core.canonical import CanonicalError, digest, loads
from ..core.errors import EXIT, DsiError, fail

CALL, CANCEL, ANSWER = "dsi.process-call.v0", "dsi.process-cancel.v0", "dsi.process-answer.v0"
MAX_TIMEOUT_MS = 600_000
_ID = re.compile(r"[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*")
_METHOD = re.compile(r"[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*")
_REVISION = re.compile(r"[0-9a-f]{40}")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,79}")


class NativeError(DsiError):
    """The process itself refused or failed. The connection is still in order."""


def _text(value: Any, form: re.Pattern[str], limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit and form.fullmatch(value) is not None


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def request(identity: str, method: str, value: Any, *, revision: str = "", timeout_ms: int) -> dict[str, Any]:
    message = {"schema": CALL, "id": identity, "method": method, "revision": revision, "input_digest": digest(value), "timeout_ms": timeout_ms, "input": value}
    return read_request(message)


def read_request(message: Any) -> dict[str, Any]:
    """The checked request. A digest that does not fit its input is drift, because somebody changed one of them."""
    if not isinstance(message, dict) or message.get("schema") != CALL:
        fail("drift", "protocol_version_unknown")
    if set(message) != {"schema", "id", "method", "revision", "input_digest", "timeout_ms", "input"}:
        fail("usage", "request_fields_unknown")
    if not _text(message["id"], _ID, 128) or not _text(message["method"], _METHOD, 80):
        fail("usage", "request_name_invalid")
    if message["revision"] != "" and not _text(message["revision"], _REVISION, 40):
        fail("usage", "revision_invalid")
    if not _whole(message["timeout_ms"]) or not 1 <= message["timeout_ms"] <= MAX_TIMEOUT_MS:
        fail("usage", "deadline_invalid")
    if message["input_digest"] != digest(message["input"]):
        fail("drift", "input_digest_mismatch")
    return message


def success(to: Mapping[str, Any], result: Any) -> dict[str, Any]:
    return {**_head(to), "result": result}


def failure(to: Mapping[str, Any], error: DsiError) -> dict[str, Any]:
    return {**_head(to), "error": {"kind": error.kind, "code": error.code}}


def _head(to: Mapping[str, Any]) -> dict[str, Any]:
    return {"schema": ANSWER, "id": to["id"], "input_digest": to["input_digest"]}


def read_answer(line: bytes, to: Mapping[str, Any]) -> Any:
    """The result in the answer to this request. An answer to anything else is never read."""
    try:
        message = loads(line)
    except CanonicalError:
        fail("internal", "response_malformed")
    if not isinstance(message, dict):
        fail("internal", "response_malformed")
    if message.get("schema") != ANSWER:
        fail("drift", "protocol_version_unknown")
    if set(message) not in ({"schema", "id", "input_digest", "result"}, {"schema", "id", "input_digest", "error"}):
        fail("internal", "response_fields_unknown")
    if message["id"] != to["id"]:
        fail("drift", "response_to_another_request")
    if message["input_digest"] != to["input_digest"]:
        fail("drift", "input_digest_mismatch")
    if "result" in message:
        return message["result"]
    error = message["error"]
    if (
        not isinstance(error, dict)
        or set(error) != {"kind", "code"}
        or not isinstance(error["kind"], str)
        or error["kind"] not in EXIT
        or error["kind"] == "ok"
        or not _text(error["code"], _CODE, 80)
    ):
        fail("internal", "response_error_malformed")
    raise NativeError(error["kind"], error["code"])
