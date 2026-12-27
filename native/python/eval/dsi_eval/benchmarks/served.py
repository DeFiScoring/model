"""What the runtime bench and the reliability checks need from a local model runtime, and helpers for its processes.

The runtime belongs to #119 and #120. Until one is connected the benches are `unavailable`.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from threading import Event
from typing import Any, NoReturn, Protocol

from ..core.canonical import CanonicalError, canonical
from ..core.errors import DsiError, fail
from ..core.exact import from_double, round_to
from ..core.schema import Schemas
from .costs import percentile
from .sheets import number

Reply = Mapping[str, Any]


class Provider(Protocol):
    def generate(self, content: str, *, out: int, seed: int | None, schema: Mapping[str, Any] | None, stop: Event | None, on_text: Callable[[str], None] | None) -> Reply:
        """text, finish, tokens_in, tokens_out and ttft_ms; prompt_ms when it is known. A failure is a DsiError with a stable code.

        Without a seed the server may reuse a prefix that it still holds. When `stop` is set, the code is `cancelled`.
        """


class Lease(Protocol):
    provider: Provider
    pid: int

    def release(self, *, forget: bool = False) -> None:
        """`forget` stops the server when nobody else uses it."""


class Supervisor(Protocol):
    def acquire(self, model_id: str) -> Lease: ...

    def counts(self) -> Mapping[str, int]:
        """loads, hits, evictions, crashes, refused, over_reservation, forgotten."""

    def load_times(self, model_id: str) -> Sequence[float]:
        """Milliseconds until the server was ready, for each start."""

    def started(self) -> Sequence[tuple[str, int]]:
        """The model and the process of every start, in order."""

    def close(self) -> None: ...


class Runtime(Protocol):
    """`stub` is True for everything that is not a real server."""

    stub: bool

    def supervisor(self, models: Sequence[Mapping[str, Any]], *, budget_bytes: int, max_restarts: int = 3, memory_of: Callable[[int], int | None] | None = None) -> Supervisor: ...


def connected(runtime: Runtime | None, spec: Mapping[str, Any]) -> Runtime:
    """Synthetic weights only. A named model goes through `trial`, which checks its terms first."""
    if spec.get("synthetic") is not True:
        fail("refused", "synthetic_weights_only")
    if runtime is None:
        fail("unavailable", "no_runtime_connected")
    return runtime


def call(
    provider: Provider,
    content: str,
    *,
    out: int = 32,
    seed: int | None = None,
    schema: Mapping[str, Any] | None = None,
    stop: Event | None = None,
    on_text: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    said = provider.generate(content, out=out, seed=seed, schema=schema, stop=stop, on_text=on_text)
    fields = ("text", "finish", "tokens_in", "tokens_out", "ttft_ms", "prompt_ms")
    return {**{k: said.get(k) for k in fields}, "wall_ms": (time.perf_counter() - started) * 1000}


def code_of(work: Callable[[], Any]) -> str:
    """ "ok", or the stable code of the failure."""
    try:
        work()
    except DsiError as error:
        return error.code
    return "ok"


def rounded(value: Any, digits: int = 1) -> float | int | None:
    if not number(value):
        return None
    scaled = round_to(from_double(float(value) * 10**digits))
    return scaled / 10**digits if scaled % 10**digits else scaled // 10**digits


def middle(values: Sequence[Any]) -> float | int | None:
    return rounded(percentile(values, 50))


def follows(text: Any, schema: Mapping[str, Any]) -> bool:
    """Whether the text is JSON that follows the schema."""

    def no(_: str) -> NoReturn:
        raise ValueError("not JSON")

    schemas = Schemas()
    schemas.add("answer", schema)
    try:
        value = json.loads(text, parse_constant=no)
        canonical(value)  # an integer that a double cannot hold is refused, also where the schema allows integers
        return not schemas.errors("answer", value)
    except (ValueError, TypeError, RecursionError, CanonicalError):
        return False


# Processes. Linux only: elsewhere a value is unknown. -----------------------------------------------------------------


def _proc(pid: int, name: str) -> str:
    try:
        return Path(f"/proc/{pid}/{name}").read_text("utf-8", "replace")
    except OSError:
        return ""


def resident_bytes(pid: int) -> int | None:
    """Memory that a process holds now, with the weights that are mapped from the file."""
    found = re.search(r"^VmRSS:\s+([0-9]+) kB", _proc(pid, "status"), re.M)
    return int(found[1]) * 1024 if found else None


def alive(pid: int) -> bool:
    status = _proc(pid, "status")
    return bool(status) and re.search(r"^State:\s+Z", status, re.M) is None


def ticks(pid: int) -> int | None:
    """Processor time of a process, in clock ticks of 10 ms."""
    fields = _proc(pid, "stat").rpartition(")")[2].split()
    return int(fields[11]) + int(fields[12]) if len(fields) > 12 else None


def open_files(pid: int) -> int | None:
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return None


def memory_holds(pid: int, text: str) -> bool | None:
    """Looks for a text in the memory that a process can write. None when that memory cannot be read.

    Use it only for a process that this program started.
    """
    wanted, size, read = text.encode(), 1 << 22, 0
    areas = [line.split()[0].split("-") for line in _proc(pid, "maps").splitlines() if re.match(r"\S+ rw", line) and "[v" not in line]
    try:
        memory = open(f"/proc/{pid}/mem", "rb", buffering=0)
    except OSError:
        return None
    with memory:
        for start, end in ((int(a, 16), int(b, 16)) for a, b in areas):
            for at in range(start, end, size):
                try:
                    # The parts overlap by the length of the text, so that it is also found on a border.
                    part = os.pread(memory.fileno(), min(size + len(wanted), end - at), at)
                except OSError:
                    continue
                read += len(part)
                if wanted in part:
                    return True
    return False if read else None


def idle_after(pid: int, started: float, *, quiet_s: float = 0.06, limit_s: float = 20) -> float | None:
    """Milliseconds from `started` until the process stopped using the processor. None when that was not seen."""
    last, quiet = ticks(pid), time.perf_counter()
    if last is None:
        return None
    while time.perf_counter() - quiet < quiet_s:
        if time.perf_counter() - started > limit_s:
            return None
        time.sleep(0.005)
        now = ticks(pid)
        if now != last:
            last, quiet = now, time.perf_counter()
    return (quiet - started) * 1000
