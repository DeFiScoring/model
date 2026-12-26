"""Canonical JSON, digests and the process protocol of DSI for Python. It needs only the standard library.

Rust is the reference (`native/rust/crates/dsi-contracts`). Both are checked against `migration/contracts/vectors`.
A message is never an authorization: signatures and permissions are checked by the Rust authority.
"""

import hashlib
import json
import os
import re
import selectors
import signal
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from typing import IO, Any

MAX_LINE = 8 * 1024 * 1024
MAX_DEADLINE_MS = 3_600_000
MAX_SAFE_INTEGER = 2**53 - 1
MAX_DEPTH = 64
EXIT = {"failed": 1, "usage": 2, "refused": 3, "drift": 4, "abstained": 5, "unavailable": 6, "internal": 70}

ID = re.compile(r"[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*")
COMMIT = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
REASON = re.compile(r"[a-z][a-z0-9_]{0,79}")
UTC = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{3}))?Z")
INTEGER = re.compile(r"0|-?[1-9][0-9]{0,77}")
DECIMAL = re.compile(r"0|-?[1-9][0-9]{0,77}|-?(?:0|[1-9][0-9]{0,77})\.[0-9]{0,77}[1-9]")
QUOTED = re.compile(r'["\\\x00-\x1f]')
SHORT = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}
REQUEST = {"schema", "id", "command", "revision", "input", "input_digest", "deadline_ms"}
RESPONSE = {"schema", "id", "input_digest", "output", "output_digest", "error"}


class DsiError(Exception):
    """A failure with a kind, which selects the exit code, and a stable code without raw input."""

    def __init__(self, kind: str, code: str) -> None:
        super().__init__(f"{kind}:{code}")
        self.kind, self.code, self.exit = kind, code, EXIT[kind]


def _usage(code: str) -> DsiError:
    return DsiError("usage", code)


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise _usage("duplicate_name")
    return out


def _number(text: str) -> int | float:
    mantissa = re.split("[eE]", text)[0]
    digits = re.sub("[^0-9]", "", mantissa).strip("0")
    value = float(text)
    if value in (float("inf"), float("-inf")) or (value == 0 and digits):
        raise _usage("number_out_of_range")
    if value.is_integer() and abs(value) > MAX_SAFE_INTEGER:
        raise _usage("unsafe_integer")
    if len(digits) > 17:
        raise _usage("inexact_number")
    return int(value) if value.is_integer() else value


def _constant(_: str) -> Any:
    raise _usage("malformed_json")


def _depth(text: str) -> int:
    deepest = level = 0
    for c in re.findall(r"[\[\]{}]", re.sub(r'"(?:[^"\\]|\\.)*"', "", text)):
        level += 1 if c in "[{" else -1
        deepest = max(deepest, level)
    return deepest


def parse(data: bytes) -> Any:
    """Reads one JSON document and refuses everything that another language could read in a different way."""
    if data.startswith(b"\xef\xbb\xbf"):
        raise _usage("byte_order_mark")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _usage("invalid_utf8") from None
    if _depth(text) > MAX_DEPTH:
        raise _usage("nested_too_deep")
    try:
        value = json.loads(text, object_pairs_hook=_object, parse_int=_number, parse_float=_number, parse_constant=_constant)
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise _usage("lone_surrogate") from None
    except json.JSONDecodeError:
        raise _usage("malformed_json") from None
    return value


def _text(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _usage("lone_surrogate") from None
    return '"' + QUOTED.sub(lambda m: SHORT.get(m[0]) or f"\\u{ord(m[0]):04x}", value) + '"'


def _double(value: float) -> str:
    """The shortest digits that give the same double, laid out as ECMAScript does."""
    if value != value or value in (float("inf"), float("-inf")):
        raise _usage("number_out_of_range")
    if value.is_integer() and abs(value) <= MAX_SAFE_INTEGER:
        return str(int(value))
    mantissa, _, exponent = repr(abs(value)).partition("e")
    whole, _, rest = mantissa.partition(".")
    rest = "" if rest == "0" else rest
    point = len(whole) + int(exponent or 0)
    digits = whole + rest
    point -= len(digits) - len(digits.lstrip("0"))
    digits = digits.strip("0")
    sign = "-" if value < 0 else ""
    if len(digits) <= point <= 21:
        return sign + digits + "0" * (point - len(digits))
    if 0 < point <= 21:
        return f"{sign}{digits[:point]}.{digits[point:]}"
    if -6 < point <= 0:
        return f"{sign}0.{'0' * -point}{digits}"
    tail = f".{digits[1:]}" if len(digits) > 1 else ""
    return f"{sign}{digits[0]}{tail}e{'+' if point > 0 else '-'}{abs(point - 1)}"


def canonical(value: Any) -> str:
    """Deterministic JSON: names in the order of their UTF-16 code units, no space."""
    if value is None:
        return "null"
    if value is True or value is False:
        return "true" if value else "false"
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise _usage("unsafe_integer")
        return str(value)
    if isinstance(value, float):
        return _double(value)
    if isinstance(value, list | tuple):
        return "[" + ",".join(canonical(v) for v in value) + "]"
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        names = sorted(value, key=lambda k: k.encode("utf-16-be", "surrogatepass"))
        return "{" + ",".join(f"{_text(k)}:{canonical(value[k])}" for k in names) + "}"
    raise _usage("not_json")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest(value: Any) -> str:
    """The SHA-256 of the canonical JSON."""
    return sha256(canonical(value).encode())


def utc_millis(text: str) -> int | None:
    """Milliseconds since 1970 for a contract timestamp, or None."""
    match = UTC.fullmatch(text)
    if not match:
        return None
    year, month, day, hour, minute, second, milli = (int(g or 0) for g in match.groups())
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    days = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    if not (1 <= month <= 12 and 1 <= day <= days[month - 1] and hour < 24 and minute < 60 and second < 60):
        return None
    before = year - 1
    total = 365 * year + (before // 4 - before // 100 + before // 400 + 1) + sum(days[: month - 1]) + day - 1 - 719_528
    return ((total * 24 + hour) * 60 + minute) * 60_000 + second * 1000 + milli


def is_integer(text: str) -> bool:
    return INTEGER.fullmatch(text) is not None


def is_decimal(text: str) -> bool:
    return DECIMAL.fullmatch(text) is not None


def is_uint256(text: str) -> bool:
    return is_integer(text) and 0 <= int(text) < 2**256


def pae(payload_type: str, body: bytes) -> bytes:
    """The bytes that a DSSE v1 signature covers."""
    return f"DSSEv1 {len(payload_type.encode())} {payload_type} {len(body)} ".encode() + body


def _matches(pattern: re.Pattern[str], value: Any, most: int = 128) -> bool:
    return isinstance(value, str) and len(value) <= most and pattern.fullmatch(value) is not None


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_message(name: str, m: Any) -> bool:
    """True when a value fits `process-request.v1` or `process-response.v1`, with a digest that matches."""
    keys = REQUEST if name == "process-request" else RESPONSE
    if not isinstance(m, dict) or m.keys() != keys or m["schema"] != f"dsi.{name}.v1" or not _matches(ID, m["id"]):
        return False
    if name == "process-request":
        fits = _matches(ID, m["command"]) and (m["revision"] is None or _matches(COMMIT, m["revision"]))
        limit = _whole(m["deadline_ms"]) and 1 <= m["deadline_ms"] <= MAX_DEADLINE_MS
        return fits and limit and bool(m["input_digest"] == digest(m["input"]))
    if not _matches(SHA256, m["input_digest"]):
        return False
    e = m["error"]
    if e is None:
        return bool(m["output_digest"] == digest(m["output"]))
    fits = isinstance(e, dict) and e.keys() == {"kind", "code"} and isinstance(e["kind"], str) and e["kind"] in EXIT and _matches(REASON, e["code"])
    return fits and m["output"] is None and m["output_digest"] is None


def _line(name: str, message: dict[str, Any]) -> bytes:
    if not is_message(name, message):
        raise _usage("invalid_" + name.replace("-", "_"))
    data = canonical(message).encode() + b"\n"
    if len(data) > MAX_LINE:
        raise _usage("message_too_large")
    return data


def read_message(stream: IO[bytes], name: str) -> dict[str, Any] | None:
    """The next message, or None at the end of the stream."""
    data = stream.readline(MAX_LINE)
    if not data:
        return None
    if not data.endswith(b"\n"):
        raise _usage("message_too_large" if len(data) == MAX_LINE else "message_truncated")
    message = parse(data)
    if not is_message(name, message):
        raise _usage("invalid_" + name.replace("-", "_"))
    assert isinstance(message, dict)
    return message


def serve(stdin: IO[bytes], stdout: IO[bytes], handle: Callable[[dict[str, Any]], Any]) -> None:
    """Answers requests until the input ends. The first malformed message raises, because nothing after it can be trusted."""
    seen: set[str] = set()
    while (request := read_message(stdin, "process-request")) is not None:
        if request["id"] in seen:
            raise _usage("request_repeated")
        seen.add(request["id"])
        base = {"schema": "dsi.process-response.v1", "id": request["id"], "input_digest": request["input_digest"]}
        try:
            output = handle(request)
            data = _line("process-response", {**base, "output": output, "output_digest": digest(output), "error": None})
        except DsiError as e:
            data = _line("process-response", {**base, "output": None, "output_digest": None, "error": {"kind": e.kind, "code": e.code}})
        stdout.write(data)
        stdout.flush()


def call(argv: Sequence[str], env: Mapping[str, str], cwd: str, command: str, value: Any, deadline_ms: int, revision: str | None = None) -> Any:
    """Starts a program by its path, sends one request and returns the output. The process group is stopped on every path."""
    request = {
        "schema": "dsi.process-request.v1", "id": "request.one", "command": command, "revision": revision,
        "input": value, "input_digest": digest(value), "deadline_ms": deadline_ms,
    }  # fmt: skip
    data = _line("process-request", request)
    if not argv or not os.path.isabs(argv[0]):
        raise _usage("program_path_not_absolute")
    try:
        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=dict(env), cwd=cwd, start_new_session=True)
    except OSError:
        raise DsiError("unavailable", "peer_not_started") from None
    try:
        out = _exchange(child, data, deadline_ms / 1000)
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    lines = out.split(b"\n", 1)
    if not out:
        raise DsiError("unavailable", "peer_gave_no_answer")
    if len(out) > MAX_LINE and len(lines[0]) >= MAX_LINE:
        raise _usage("message_too_large")
    if len(lines) < 2:
        raise _usage("message_truncated")
    answer = parse(lines[0])
    if not is_message("process-response", answer):
        raise _usage("invalid_process_response")
    if lines[1]:
        raise _usage("answer_repeated")
    if answer["id"] != request["id"] or answer["input_digest"] != request["input_digest"]:
        raise _usage("answer_for_another_request")
    if child.returncode != 0:
        raise DsiError("unavailable", "peer_failed")
    if answer["error"] is not None:
        raise DsiError(answer["error"]["kind"], answer["error"]["code"])
    return answer["output"]


def _exchange(child: subprocess.Popen[bytes], data: bytes, seconds: float) -> bytes:
    """Writes the request and reads at most one message and one byte, within the deadline."""
    until = time.monotonic() + seconds
    assert child.stdin and child.stdout
    out = bytearray()
    with selectors.DefaultSelector() as ready, child.stdin as stdin, child.stdout as stdout:
        os.set_blocking(stdin.fileno(), False)
        ready.register(stdin, selectors.EVENT_WRITE)
        ready.register(stdout, selectors.EVENT_READ)
        rest = memoryview(data)
        while True:
            events = ready.select(max(0.0, until - time.monotonic()))
            if not events:
                raise DsiError("unavailable", "deadline_exceeded")
            for key, _ in events:
                if key.fileobj is stdout:
                    part = os.read(stdout.fileno(), 65536)
                    out += part
                    if not part or len(out) > MAX_LINE:
                        break
                    continue
                try:
                    rest = rest[os.write(stdin.fileno(), rest[:65536]) :]
                except BrokenPipeError:
                    rest = rest[:0]
                if not rest:
                    ready.unregister(stdin)
                    stdin.close()
            else:
                continue
            break
    # The process is not reaped here, so its number still names its group when the group is stopped.
    while os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is None:
        if time.monotonic() >= until:
            raise DsiError("unavailable", "deadline_exceeded")
        time.sleep(0.001)
    return bytes(out)
