"""Answers requests for the evaluator's own neutral checks. Clients in other languages use it to test the messages."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any, BinaryIO

from ..core.canonical import CanonicalError, canonical, digest, loads
from ..core.contracts import CONTRACTS, problems
from ..core.errors import EXIT, DsiError, fail
from .messages import CANCEL, failure, read_request, success


def _digest(value: Any) -> Any:
    if not isinstance(value, dict) or set(value) != {"value"}:
        fail("usage", "input_form_invalid")
    return {"digest": digest(value["value"])}


def _problems(value: Any) -> Any:
    if not isinstance(value, dict) or set(value) != {"contract", "value"} or not isinstance(value["contract"], str) or value["contract"] not in CONTRACTS:
        fail("usage", "input_form_invalid")
    return {"problems": problems(value["contract"], value["value"])}


OPERATIONS: dict[str, Callable[[Any], Any]] = {"canonical.digest": _digest, "contract.problems": _problems}


def answer(message: dict[str, Any], operations: dict[str, Callable[[Any], Any]]) -> dict[str, Any]:
    start = time.monotonic()
    try:
        run = operations.get(message["method"]) or fail("unavailable", "method_unknown")
        output = run(message["input"])
        if (time.monotonic() - start) * 1000 > message["timeout_ms"]:
            fail("unavailable", "deadline_exceeded")
        return success(message, output)
    except DsiError as error:
        return failure(message, error)
    except Exception:  # the text of an unknown error can hold the input, so only its class leaves
        return failure(message, DsiError("internal", "internal"))


def serve(source: BinaryIO, target: BinaryIO, operations: dict[str, Callable[[Any], Any]] | None = None, max_line_bytes: int = 8 * 1024 * 1024) -> int:
    """Works through the lines one after the other. A line that is not a request ends the process, because its sender is unknown."""
    while line := source.readline(max_line_bytes + 1):
        if len(line) > max_line_bytes or not line.endswith(b"\n"):
            return EXIT["usage"]
        try:
            message = loads(line)
            if isinstance(message, dict) and message.get("schema") == CANCEL:
                continue  # Work is sequential, so the request that this names has been answered already.
            message = read_request(message)
        except CanonicalError:
            return EXIT["usage"]
        except DsiError as error:
            return error.exit
        target.write(canonical(answer(message, OPERATIONS if operations is None else operations)).encode() + b"\n")
        target.flush()
    return EXIT["ok"]


if __name__ == "__main__":
    sys.exit(serve(sys.stdin.buffer, sys.stdout.buffer))
