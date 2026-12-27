"""Runs one parse in a separate process: bytes on stdin, JSON on stdout.

Started by restricted.py as `python -I parse_worker.py MEMORY_MB CPU_SECONDS` with an empty environment.
Input: 4-byte big-endian header length, JSON header, bytes.
"""

from __future__ import annotations

import codecs
import json
import os
import re
import resource
import struct
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

_PACKAGE = Path(__file__).resolve().parents[1]
_CODE = re.compile("[a-z][a-z0-9_]*")
_CLOSED = ("os.", "socket.", "subprocess.", "ctypes.", "shutil.", "tempfile.", "mmap.", "pty.", "resource.", "signal.", "sqlite3.", "fcntl.", "syslog.")
_WRITING = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _load() -> Callable[..., Any]:
    """All parser code, before anything is locked. -I leaves the package folder out of the search path."""
    if str(_PACKAGE.parent) not in sys.path:
        sys.path.insert(0, str(_PACKAGE.parent))
    from dsi_intelligence.intake.parsers.index import parse_member

    for name in ("utf-8", "latin-1", "utf-16-le"):
        codecs.lookup(name)
    return parse_member


def _confine(memory_mb: int, cpu_seconds: int) -> None:
    """Resource limits of the operating system, and an audit hook that refuses files, processes and sockets.

    The hook sees what Python code does. It is containment for a parser without foreign code and no qualified sandbox.
    """
    memory = memory_mb * 1024 * 1024
    for what, limit in (
        (resource.RLIMIT_AS, memory), (resource.RLIMIT_CPU, cpu_seconds), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NPROC, 0),
    ):
        resource.setrlimit(what, (limit, limit))
    import regex

    # A late import may still read the code itself, and nothing else.
    folder = lambda file, up: str(Path(os.path.abspath(file)).parents[up])
    code = tuple(f"{d}{os.sep}" for d in (str(_PACKAGE), folder(os.__file__, 0), folder(regex.__file__, 1)))

    def inside(path: Any) -> bool:
        return isinstance(path, str) and f"{os.path.abspath(path)}{os.sep}".startswith(code)

    def watch(event: str, args: tuple[Any, ...]) -> None:
        if event == "open":
            allowed = inside(args[0]) and not (args[2] or 0) & _WRITING
        elif event in ("os.listdir", "os.scandir"):
            allowed = inside(args[0])
        else:
            allowed = not event.startswith(_CLOSED)
        if not allowed:
            raise PermissionError("closed in the parse process")

    sys.addaudithook(watch)


def _answer(parse: Callable[..., Any], data: bytes) -> dict[str, Any]:
    try:
        size = struct.unpack_from(">I", data)[0]
        header = json.loads(data[4 : 4 + size])
        return {"ok": True, "result": parse(name=header["name"], limits=header.get("limits"), bytes=data[4 + size :])}
    except MemoryError:
        raise
    except Exception as e:
        # Only a stable reason leaves the process. The text of an exception can repeat the input.
        code = getattr(e, "code", None)
        return {"ok": False, "code": code if isinstance(code, str) and _CODE.fullmatch(code) else "parser_error"}


def main() -> None:
    parse = _load()
    _confine(int(sys.argv[1]), int(sys.argv[2]))
    try:
        # The encoder of the standard library is used, because the parent reads this once and stores nothing of it as it is.
        out = json.dumps(_answer(parse, sys.stdin.buffer.read()), separators=(",", ":")).encode()
        sys.stdout.buffer.write(out)
        sys.stdout.buffer.flush()
    except MemoryError:
        os._exit(1)


if __name__ == "__main__":
    main()
