"""The two messages and their checks. A message is data. It proves nothing about who sent it and it authorizes nothing."""

from __future__ import annotations

import re
from typing import Any

from ..core.canonical import CanonicalError, canonical, digest, is_digest, loads
from ..core.errors import EXIT, DsiError, fail

MAX_LINE = 8 * 1024 * 1024
MAX_DEADLINE_MS = 3_600_000
REQUEST, RESPONSE = "process-request", "process-response"
_FIELDS = {
    REQUEST: {"schema", "id", "command", "revision", "input", "input_digest", "deadline_ms"},
    RESPONSE: {"schema", "id", "input_digest", "output", "output_digest", "error"},
}
_ID = re.compile(r"[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,79}")
_REVISION = re.compile(r"[0-9a-f]{40}")


def _text(value: Any, form: re.Pattern[str]) -> bool:
    return isinstance(value, str) and len(value) <= 128 and form.fullmatch(value) is not None


def _is_error(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != {"kind", "code"}:
        return False
    return isinstance(value["kind"], str) and value["kind"] in EXIT and value["kind"] != "ok" and _text(value["code"], _CODE)


def is_message(name: str, value: Any) -> bool:
    """True when the value has exactly the fields of the message and every digest in it matches."""
    if not isinstance(value, dict) or set(value) != _FIELDS[name] or value["schema"] != f"dsi.{name}.v1" or not _text(value["id"], _ID):
        return False
    if name == REQUEST:
        limit = value["deadline_ms"]
        whole = isinstance(limit, int) and not isinstance(limit, bool)
        named = _text(value["command"], _ID) and (value["revision"] is None or _text(value["revision"], _REVISION))
        return whole and 1 <= limit <= MAX_DEADLINE_MS and named and value["input_digest"] == digest(value["input"])
    if not is_digest(value["input_digest"]):
        return False
    if value["error"] is None:
        return bool(value["output_digest"] == digest(value["output"]))
    return _is_error(value["error"]) and value["output"] is None and value["output_digest"] is None


def write(name: str, value: dict[str, Any]) -> bytes:
    """The line of a message. It is read again before it leaves, so nothing goes out that the other side has to refuse."""
    try:
        data = canonical(value).encode("utf-8")
        loads(data)
    except CanonicalError as error:
        fail("usage", str(error))
    if not is_message(name, value):
        fail("usage", "invalid_" + name.replace("-", "_"))
    if len(data) >= MAX_LINE:
        fail("usage", "message_too_large")
    return data + b"\n"


def read(name: str, line: bytes) -> dict[str, Any]:
    try:
        value = loads(line)
    except CanonicalError as error:
        fail("usage", str(error))
    if not is_message(name, value):
        fail("usage", "invalid_" + name.replace("-", "_"))
    assert isinstance(value, dict)  # noqa: S101
    return value


def request(command: str, value: Any, *, revision: str | None = None, deadline_ms: int, identity: str = "request.one") -> dict[str, Any]:
    try:
        seal = digest(value)
    except CanonicalError as error:
        fail("usage", str(error))
    return {"schema": "dsi.process-request.v1", "id": identity, "command": command, "revision": revision, "input": value, "input_digest": seal, "deadline_ms": deadline_ms}


def response(to: dict[str, Any], output: Any = None, error: DsiError | None = None) -> dict[str, Any]:
    head = {"schema": "dsi.process-response.v1", "id": to["id"], "input_digest": to["input_digest"]}
    if error is not None:
        return {**head, "output": None, "output_digest": None, "error": {"kind": error.kind, "code": error.code}}
    return {**head, "output": output, "output_digest": digest(output), "error": None}
