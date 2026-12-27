"""The evaluator's own neutral commands for clients in other languages.

`python3 -m dsi_eval.wire serve` answers requests. `python3 -m dsi_eval.wire call COMMAND INPUT DEADLINE_MS PROGRAM [ARG...]` sends one.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Mapping
from typing import Any, BinaryIO

from ..core.canonical import CanonicalError, canonical, digest, loads
from ..core.contracts import CONTRACTS, problems
from ..core.errors import EXIT, DsiError, fail
from .client import call
from .messages import MAX_LINE, REQUEST, RESPONSE, read, response, write

Command = Callable[[Any], Any]


def _digest(value: Any) -> Any:
    if not isinstance(value, dict) or not isinstance(value.get("text"), str):
        fail("usage", "text_required")
    try:
        document = loads(value["text"])
        return {"canonical": canonical(document), "digest": digest(document)}
    except CanonicalError as error:
        fail("usage", str(error))


def _problems(value: Any) -> Any:
    if not isinstance(value, dict) or set(value) != {"contract", "value"} or not isinstance(value["contract"], str) or value["contract"] not in CONTRACTS:
        fail("usage", "input_form_invalid")
    return problems(value["contract"], value["value"])


def _refuse(_: Any) -> Any:
    fail("refused", "not_allowed")


COMMANDS: Mapping[str, Command] = {
    "canonical.digest": _digest,
    "contract.problems": _problems,
    "echo": lambda value: value,
    "refuse": _refuse,
    "wait": lambda value: time.sleep(value["ms"] / 1000),
}


def answer(message: dict[str, Any], commands: Mapping[str, Command]) -> bytes:
    try:
        run = commands.get(message["command"]) or fail("usage", "unknown_command")
        return write(RESPONSE, response(message, run(message["input"])))
    except DsiError as error:
        return write(RESPONSE, response(message, error=error))
    except Exception:  # The text of an unknown error can hold the input, so only its class leaves.
        return write(RESPONSE, response(message, error=DsiError("internal", "unexpected")))


def serve(source: BinaryIO, target: BinaryIO, commands: Mapping[str, Command] = COMMANDS) -> None:
    """Answers in order until the input ends. The first message that is not a request ends it, because nothing after it can be trusted."""
    seen: set[str] = set()
    while line := source.readline(MAX_LINE):
        if not line.endswith(b"\n"):
            fail("usage", "message_too_large" if len(line) == MAX_LINE else "message_truncated")
        message = read(REQUEST, line)
        if message["id"] in seen:
            fail("usage", "request_repeated")
        seen.add(message["id"])
        target.write(answer(message, commands))
        target.flush()


def main(args: list[str]) -> int:
    try:
        match args:
            case ["serve"]:
                serve(sys.stdin.buffer, sys.stdout.buffer)
            case ["call", command, value, deadline, *program] if program and deadline.isdecimal():
                output = call(program, command, loads(value), deadline_ms=int(deadline), env={"PATH": os.environ.get("PATH", "")})
                sys.stdout.buffer.write(canonical(output).encode() + b"\n")
            case _:
                fail("usage", "usage")
    except CanonicalError as error:
        print(f"usage:{error}", file=sys.stderr)
        return EXIT["usage"]
    except DsiError as error:
        print(f"{error.kind}:{error.code}", file=sys.stderr)
        return error.exit
    return EXIT["ok"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
