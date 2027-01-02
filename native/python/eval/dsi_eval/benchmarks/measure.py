"""Measures a command, or an importable function, at one and at two times the load.

    python3 -m dsi_eval.benchmarks.measure run --runs 20 --input FILE -- COMMAND [ARGUMENT ...]
    python3 -m dsi_eval.benchmarks.measure compare FIRST.json SECOND.json

Load is the number of runs at the same time. Each load does `runs` times `load` runs, so each lane does equal work.
A run is one whole process, with its start. Every row says whether it is a real run, a stub or unrun.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, is_digest, loads, pretty, seal, sealed, sha256
from ..core.errors import ROOT, DsiError, fail
from . import host
from .costs import percentile
from .sheets import number, positive, whole

SCHEMA = "dsi.eval-measurement/1"
KINDS = ("real", "stub")
LOADS = (1, 2)
_STARTER = Path(__file__).with_name("_run_one.py")
_POLL_S = 0.05
_COMPARABLE = ("wall_ms_p50", "wall_ms_p95", "cpu_ms_p50", "throughput_per_s", "peak_rss_bytes")


@dataclass(frozen=True)
class Work:
    """What to run. The caller has to say whether it is real work or a stub."""

    label: str
    argv: tuple[str, ...]
    data: bytes = b""
    kind: str = "real"
    cwd: Path = ROOT / "native" / "python" / "eval"


@dataclass(frozen=True)
class _Run:
    outcome: str  # completed, failed, timeout or cancelled
    wall_ms: float = 0.0
    cpu_ms: float = 0.0
    peak_bytes: int = 0
    floor_bytes: int = 0
    output: str = ""


def call_of(function: Callable[[bytes], Any], data: bytes = b"", *, label: str = "", kind: str = "real") -> Work:
    """Work that calls this function in a new process. The function has to be importable by its name."""
    module, name = getattr(function, "__module__", "__main__"), getattr(function, "__qualname__", "")
    if module == "__main__" or not name.isidentifier() or getattr(importlib.import_module(module), name, None) is not function:
        fail("usage", "function_not_importable")
    argv = (sys.executable, "-m", "dsi_eval.benchmarks._call_one", module, name)
    return Work(label or f"{module}.{name}", argv, data, kind)


def _kill(process: subprocess.Popen[bytes]) -> None:
    """The starter leads its own group, so this also stops the command and what it started."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def _wait(process: subprocess.Popen[bytes], timeout_s: float, cancel: threading.Event) -> str | None:
    """None when the starter ended by itself. The times come from the starter, so this poll does not change them."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            process.wait(min(_POLL_S, max(0.0, deadline - time.monotonic())))
            return None
        except subprocess.TimeoutExpired:
            if cancel.is_set():
                return "cancelled"
            if time.monotonic() >= deadline:
                return "timeout"


def _once(work: Work, timeout_s: float, cancel: threading.Event) -> _Run:
    if cancel.is_set():
        return _Run("cancelled")
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as report, tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as said:
        given.write(work.data)
        given.seek(0)
        argv = [sys.executable, "-I", "-S", str(_STARTER), str(writer), *work.argv]
        try:
            process = subprocess.Popen(argv, stdin=given, stdout=said, stderr=subprocess.DEVNULL, cwd=work.cwd, pass_fds=(writer,), start_new_session=True)
        finally:
            os.close(writer)
        try:
            stopped = _wait(process, timeout_s, cancel)
        finally:
            _kill(process)
        if stopped:
            return _Run(stopped)
        numbers = report.read().split()
        if len(numbers) != 6:
            return _Run("failed")
        code, started, ended, cpu, peak, floor = map(int, numbers)
        wall_ms, cpu_ms = (ended - started) / 1e6, cpu / 1e6
        if code != 0:
            return _Run("failed", wall_ms, cpu_ms, peak, floor)
        said.seek(0)
        output = hashlib.file_digest(said, "sha256").hexdigest()
        return _Run("completed", wall_ms, cpu_ms, peak, floor, output)


def _memory(done: Sequence[_Run]) -> dict[str, Any]:
    """The system reports at least the size of the starter. A peak at that limit says nothing about the command."""
    if not done:
        return {"peak_rss_bytes": None, "peak_rss_state": "unknown"}
    peak, floor = max(r.peak_bytes for r in done), max(r.floor_bytes for r in done)
    if peak <= floor * 1.05:
        return {"peak_rss_bytes": None, "peak_rss_state": "below_what_can_be_seen", "peak_rss_at_most_bytes": peak}
    return {"peak_rss_bytes": peak, "peak_rss_state": "measured"}


def _row(work: Work, load: int, planned: int, runs: Sequence[_Run], elapsed_s: float) -> dict[str, Any]:
    done = [r for r in runs if r.outcome == "completed"]
    wall, outputs = [r.wall_ms for r in done], {r.output for r in done}
    return {
        "load": load,
        "kind": work.kind,
        "reason": None,
        "planned": planned,
        "completed": len(done),
        "failed": sum(r.outcome == "failed" for r in runs),
        "timeouts": sum(r.outcome == "timeout" for r in runs),
        "cancelled": sum(r.outcome == "cancelled" for r in runs),
        "wall_ms_p50": percentile(wall, 50),
        "wall_ms_p95": percentile(wall, 95),
        "cpu_ms_p50": percentile([r.cpu_ms for r in done], 50),
        "cpu_ms_total": sum(r.cpu_ms for r in done) if done else None,
        "throughput_per_s": len(done) / elapsed_s if done else None,
        **_memory(done),
        "output_digest": outputs.pop() if len(outputs) == 1 else None,
    }


def _unrun(load: int, planned: int, reason: str) -> dict[str, Any]:
    numbers = ("completed", "failed", "timeouts", "cancelled", "wall_ms_p50", "wall_ms_p95", "cpu_ms_p50", "cpu_ms_total", "throughput_per_s", "peak_rss_bytes", "output_digest")
    return {"load": load, "kind": "unrun", "reason": reason, "planned": planned, "peak_rss_state": "unknown", **dict.fromkeys(numbers)}


def measure(work: Work, *, runs: int, timeout_s: float, cancel: threading.Event | None = None, loads: Sequence[int] = LOADS) -> dict[str, Any]:
    """One sealed document with a row for each load."""
    if work.kind not in KINDS or not work.argv or not (whole(runs) and runs >= 1) or not positive(timeout_s) or any(not whole(n) or n < 1 for n in loads):
        fail("usage", "bad_measurement")
    cancel = cancel or threading.Event()
    found = shutil.which(work.argv[0]) is not None

    def level(load: int) -> dict[str, Any]:
        planned = runs * load
        if not found:
            return _unrun(load, planned, "command_not_found")
        if cancel.is_set():
            return _unrun(load, planned, "cancelled")
        started = time.monotonic()
        with ThreadPoolExecutor(load) as pool:
            results = list(pool.map(lambda _: _once(work, timeout_s, cancel), range(planned)))
        return _row(work, load, planned, results, time.monotonic() - started)

    return seal(
        {
            "schema": SCHEMA,
            "label": work.label,
            "input_digest": sha256(work.data),
            "runs_per_lane": runs,
            "timeout_s": timeout_s,
            "host": host.describe(),
            "source": host.source_revision(),
            "rows": [level(load) for load in loads],
        }
    )


def _refuse_row(a: Mapping[str, Any], b: Mapping[str, Any]) -> None:
    if not isinstance(a, Mapping) or not isinstance(b, Mapping):
        fail("refused", "impossible_measurement")
    if "unrun" in (a.get("kind"), b.get("kind")):
        fail("refused", "row_did_not_run")
    if a.get("kind") not in KINDS or b.get("kind") not in KINDS:
        fail("refused", "impossible_measurement")
    if a["kind"] != b["kind"]:
        fail("refused", "stub_compared_with_real")
    if a.get("load") != b.get("load") or a.get("planned") != b.get("planned"):
        fail("refused", "different_load")
    if any(row.get("completed") != row.get("planned") for row in (a, b)):
        fail("refused", "runs_not_completed")
    if not is_digest(a.get("output_digest")) or a["output_digest"] != b.get("output_digest"):
        fail("refused", "different_result")
    for row in (a, b):
        if (
            any(not whole(row.get(k)) or row[k] < 1 for k in ("planned", "completed", "load"))
            or any(not whole(row.get(k)) or row[k] != 0 for k in ("failed", "timeouts", "cancelled"))
            or any(not number(row.get(k)) or row[k] < 0 for k in _COMPARABLE[:-1])
            or row["wall_ms_p50"] > row["wall_ms_p95"]
            or row["throughput_per_s"] <= 0
            or (row.get("peak_rss_bytes") is not None and (not whole(row["peak_rss_bytes"]) or row["peak_rss_bytes"] < 1))
        ):
            fail("refused", "impossible_measurement")


def compare(first: Any, second: Any) -> dict[str, Any]:
    """Second divided by first, for each load. It refuses everything that is not equal work on an equal host."""
    for document in (first, second):
        if not sealed(document) or document.get("schema") != SCHEMA:
            fail("refused", "changed_or_unknown_measurement")
        if not isinstance(document.get("rows"), list):
            fail("refused", "impossible_measurement")
    if not is_digest(first.get("input_digest")) or first["input_digest"] != second.get("input_digest"):
        fail("refused", "different_input")
    if not isinstance(first.get("host"), Mapping) or first["host"] != second.get("host"):
        fail("refused", "different_host")
    if len(first["rows"]) != len(second["rows"]) or not first["rows"]:
        fail("refused", "different_load")
    rows = []
    for a, b in zip(first["rows"], second["rows"], strict=True):
        _refuse_row(a, b)
        ratios = {
            f"{key}_ratio": b[key] / a[key] if a.get(key) and b.get(key) else None
            for key in _COMPARABLE
        }  # fmt: skip
        rows.append({"load": a["load"], "kind": a["kind"], **ratios})
    return seal({"schema": "dsi.eval-comparison/1", "first": first["digest"], "second": second["digest"], "input_digest": first["input_digest"], "rows": rows})


def _arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="dsi_eval.benchmarks.measure")
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser("run", help="measure one command")
    run.add_argument("--runs", type=int, default=20, help="runs in each lane")
    run.add_argument("--timeout", type=float, default=60.0, help="seconds for one run")
    run.add_argument("--input", type=Path, help="file for the standard input")
    run.add_argument("--label", default="command")
    run.add_argument("--stub", action="store_true", help="the command stands for something that is not there")
    run.add_argument("command", nargs="+")
    two = actions.add_parser("compare", help="compare two saved measurements")
    two.add_argument("first", type=Path)
    two.add_argument("second", type=Path)
    return parser.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    options = _arguments(argv)
    try:
        if options.action == "compare":
            sys.stdout.write(pretty(compare(loads(options.first.read_bytes()), loads(options.second.read_bytes()))))
            return 0
        data = options.input.read_bytes() if options.input else b""
        work = Work(options.label, tuple(options.command), data, "stub" if options.stub else "real", Path.cwd())
        result = measure(work, runs=options.runs, timeout_s=options.timeout)
    except DsiError as error:
        sys.stderr.write(f"{error}\n")
        return error.exit
    except (OSError, CanonicalError):
        sys.stderr.write("unreadable_file\n")
        return 2
    sys.stdout.write(pretty(result))
    return 0 if all(r["completed"] == r["planned"] for r in result["rows"]) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
