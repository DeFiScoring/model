"""`dsi-intelligence serve`: answers the shared process protocol on standard input and output.

`cli.run` runs a command of this program: input dsi.cli-call.v1 {command, argv}, output dsi.cli-result.v1 {exit, stdout, stderr}. The caller
sets the working directory and the environment. A message authorizes nothing: a command checks the same as at the prompt.

Three commands read for another program and return data: see assistant/service.py.
"""

from __future__ import annotations

import contextlib
import io as streams
import os
import sys
from collections.abc import Sequence
from typing import Any

from ...core.errors import EXIT, DsiError, fail
from ...core.kit import has_exactly
from ...core.options import parse
from ...core.wire import MAX_LINE, serve

NAME = "serve"
SUMMARY = "Answer the shared process protocol on standard input and output: serve"


def cli_run(value: Any) -> dict[str, Any]:
    from ..cli import IO, main

    if not has_exactly(value, ["schema", "command", "argv"]) or value["schema"] != "dsi.cli-call.v1":
        fail("usage", "invalid_cli_call")
    command, argv = value["command"], value["argv"]
    if not isinstance(command, str) or not isinstance(argv, list) or not all(isinstance(a, str) and "\0" not in a for a in argv):
        fail("usage", "invalid_cli_call")
    if command == NAME:
        fail("refused", "serve_inside_serve")
    out: list[str] = []
    err: list[str] = []
    size = 0

    def keep(to: list[str]) -> Any:
        def write(s: str) -> None:
            nonlocal size
            size += len(s)
            # An answer that is cut could be read as a complete one, so a larger output is a failure.
            if size > MAX_LINE:
                raise DsiError("failed", "output_too_large")
            to.append(s)

        return write

    # A command that prints or reads by itself must not reach the stream of the protocol.
    stray = streams.StringIO()
    stdin, sys.stdin = sys.stdin, streams.TextIOWrapper(streams.BytesIO())
    try:
        with contextlib.redirect_stdout(stray):
            code = main([command, *argv], IO(keep(out), keep(err)))
    finally:
        sys.stdin = stdin
    if size > MAX_LINE:
        fail("failed", "output_too_large")
    if stray.getvalue():
        fail("internal", "output_outside_result")
    return {"schema": "dsi.cli-result.v1", "exit": code, "stdout": "".join(out), "stderr": "".join(err)}


def answer(request: dict[str, Any]) -> Any:
    if request["command"] == "cli.run":
        return cli_run(request["input"])
    from ...assistant import service

    if request["command"] not in service.METHODS:
        fail("usage", "unknown_command")
    return service.answer(request["command"], request["input"], env=os.environ)


def run(argv: Sequence[str], io: Any) -> int:
    parse(argv, {})
    serve(sys.stdin.buffer, sys.stdout.buffer, answer)
    return EXIT["ok"]
