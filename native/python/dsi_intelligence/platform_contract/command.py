"""`dsi-intelligence platform`. Answers over its own input and output, opens no port and sends nothing."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from typing import IO, Any

from ..core.errors import fail
from ..core.options import parse

NAME = "platform"
SUMMARY = (
    "Stored workflow reports in the form that a platform may read, for development: "
    "platform serve [--website DIR] [--knowledge FILE] [--exclusion FILE] "
    "[--synthetic-cohort-digest DIGEST --specialist-tools FILE [--specialist-operator FILE]]"
    " | platform describe"
)


async def run(
    argv: Sequence[str], io: Any, *, env: Mapping[str, str] | None = None, clock: Callable[[], float] = lambda: time.time() * 1000,
    streams: tuple[IO[bytes], IO[bytes]] | None = None,
) -> int:
    """streams is for tests: (input, output)."""
    spec = {name: "text" for name in ("website", "knowledge", "exclusion", "synthetic-cohort-digest", "specialist-tools", "specialist-operator")}
    given, words = parse(argv, spec, positionals=True)
    if words == ["describe"] and not given:
        from ..core.canonical import pretty
        from .describe import describe

        io.out(pretty(describe()))
        return 0
    if words != ["serve"]:
        fail("usage", "unknown_action", "serve or describe")
    from ..core.wire import serve
    from .service import Service

    service = Service(given, env=os.environ if env is None else env, clock=clock, log=io.err)
    source, sink = streams or (sys.stdin.buffer, sys.stdout.buffer)
    # The loop of the protocol waits for its input, so it gets a thread, and each answer gets its own event loop.
    await asyncio.to_thread(serve, source, sink, service.handle)
    return 0
