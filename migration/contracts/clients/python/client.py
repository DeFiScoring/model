"""Checks the Python client against the shared vectors, and lets it talk to programs in other languages.

    client.py verify VECTORS | client.py serve | client.py call COMMAND INPUT DEADLINE_MS PROGRAM [ARG...]
"""

import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import dsi_wire as wire


def refusal(data: bytes) -> str | None:
    try:
        wire.parse(data)
    except wire.DsiError as e:
        return e.code
    return None


def verify(folder: Path) -> int:
    """Prints every difference and the number of checks. No difference is exit code 0."""
    checks, wrong = 0, 0

    def same(name: str, got: Any, want: Any) -> None:
        nonlocal checks, wrong
        checks += 1
        if got != want or type(got) is not type(want):
            wrong += 1
            print(f"differs: {name}")

    def load(name: str) -> Any:
        return json.loads((folder / f"{name}.v1.json").read_bytes())

    docs = load("documents")
    for c in docs["accepted"]:
        data = c["text"].encode()
        same(f"document {c['name']} refusal", refusal(data), c["strict"])
        if c["strict"] is None:
            value = wire.parse(data)
            same(f"document {c['name']} canonical", wire.canonical(value), c["canonical"])
            same(f"document {c['name']} digest", wire.digest(value), c["digest"])
    for c in docs["refused"]:
        same(f"document {c['name']}", refusal(base64.b64decode(c["base64"])), c["strict"])
    for c in load("times")["cases"]:
        same(f"time {c['text']}", wire.utc_millis(c["text"]), c["millis"])
    for c in load("exact")["cases"]:
        got = [wire.is_integer(c["text"]), wire.is_decimal(c["text"]), wire.is_uint256(c["text"])]
        same(f"amount {c['text'][:40]!r}", got, [c["integer_string"], c["decimal_string"], c["uint256"]])
    signed = load("signatures")
    for c in signed["cases"]:
        signed_bytes = wire.pae(signed["payload_type"], wire.canonical(c["statement"]).encode())
        same("signed bytes", base64.b64encode(signed_bytes).decode(), c["pae_base64"])
    other = wire.pae(signed["other_type"]["payload_type"], base64.b64decode(signed["cases"][-1]["envelope"]["payload"]))
    same("signed bytes of another type", base64.b64encode(other).decode(), signed["other_type"]["pae_base64"])
    for c in load("messages")["cases"]:
        same(f"message {c['message']} {c['name']}", wire.is_message(c["message"], c["value"]), not c["problems"])
    print(f"python: {checks} checks, {wrong} differ")
    return 1 if wrong else 0


def answer(request: dict[str, Any]) -> Any:
    command, value = request["command"], request["input"]
    if command == "echo":
        return value
    if command == "canonical.digest":
        if not isinstance(value, dict) or not isinstance(value.get("text"), str):
            raise wire.DsiError("usage", "text_required")
        document = wire.parse(value["text"].encode())
        return {"canonical": wire.canonical(document), "digest": wire.digest(document)}
    if command == "refuse":
        raise wire.DsiError("refused", "not_allowed")
    if command == "wait":
        return time.sleep(value["ms"] / 1000)
    raise wire.DsiError("usage", "unknown_command")


def main(args: list[str]) -> int:
    try:
        match args:
            case ["verify", folder]:
                return verify(Path(folder))
            case ["serve"]:
                wire.serve(sys.stdin.buffer, sys.stdout.buffer, answer)
            case ["call", command, value, deadline, *program] if program:
                output = wire.call(program, {"PATH": os.environ["PATH"]}, "/", command, wire.parse(value.encode()), int(deadline))
                sys.stdout.buffer.write(wire.canonical(output).encode() + b"\n")
            case _:
                raise wire.DsiError("usage", "usage")
    except wire.DsiError as e:
        print(e, file=sys.stderr)
        return e.exit
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
