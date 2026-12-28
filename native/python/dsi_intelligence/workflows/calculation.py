"""Runs one exact Rust program on the cohort and turns its result into evidence. Nothing here calculates.

`dsi-anomaly replay FILE` prints one JSON line for each verdict and ends with a digest that chains all of them, so damaged,
missing, added or reordered lines are found. The typed tools of issue 214 can take its place behind the same two functions.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import signal
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..core.canonical import digest, sha256
from ..core.contracts import assert_contract
from ..core.errors import EXIT, DsiError, fail
from ..core.jsre import js
from ..core.strict import parse
from ..core.times import utc_ms
from .request import Cohort

Json = dict[str, Any]
MAX_OUTPUT, _MAX_LAST = 64 * 1024 * 1024, 64 * 1024
#: Changes of one subject that a passage shows. The newest stay.
MAX_CHANGES = 24
TOOL = "dsi-anomaly"
_REFUSAL = js(r"^([a-z]+): ([a-z][a-z0-9_]{0,79})(?:: |\n)")


@dataclass(frozen=True)
class Calculation:
    """output: the exact lines of the program. events: the same lines, read and checked."""

    tool: str
    program_sha256: str
    output: bytes
    result_digest: str
    events: Sequence[Json]


class Calculator(Protocol):
    tool: str

    async def calculate(self, cohort: Cohort, *, program_sha256: str) -> Calculation: ...


def _file_digest(file: Path) -> str:
    try:
        with file.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        raise DsiError("unavailable", "calculator_missing") from None


async def _read(stream: asyncio.StreamReader, most: int) -> bytes:
    out = bytearray()
    while part := await stream.read(65536):
        out += part
        if len(out) > most:
            fail("unavailable", "calculator_output_too_large")
    return bytes(out)


async def _run(argv: Sequence[str], cwd: str) -> tuple[int, bytes, bytes]:
    """The process group ends with this call, also when the call is cancelled."""
    try:
        child = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env={}, cwd=cwd, start_new_session=True)
    except OSError:
        raise DsiError("unavailable", "calculator_not_started") from None
    assert child.stdout and child.stderr
    reading = [asyncio.ensure_future(_read(child.stdout, MAX_OUTPUT)), asyncio.ensure_future(_read(child.stderr, _MAX_LAST))]
    try:
        out, last = await asyncio.gather(*reading)
        return await child.wait(), out, last
    finally:
        for r in reading:
            r.cancel()
        if child.returncode is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await child.wait()


def chain_of(events: Sequence[Json]) -> str:
    """The digest that the program gives for these lines."""
    chain = digest(None)
    for e in events:
        chain = digest([chain, digest(e)])
    return chain


def check_output(output: bytes, last: bytes) -> tuple[str, list[Json]]:
    """(digest of the program, its events). Any difference between the lines and the digest over them is a refusal."""
    if not output.endswith(b"\n"):
        fail("refused", "calculation_incomplete" if output else "calculation_empty")
    try:
        events, end = [parse(line) for line in output[:-1].split(b"\n")], parse(last)
    except DsiError:
        raise DsiError("refused", "calculation_malformed") from None
    stats = end.get("stats") if isinstance(end, dict) else None
    if not isinstance(stats, dict) or not all(isinstance(e, dict) for e in events):
        fail("refused", "calculation_malformed")
    chain = chain_of(events)
    kinds = [e.get("kind") for e in events]
    if chain != end.get("digest") or [kinds.count(k) for k in ("verdict", "restatement")] != [stats.get("verdicts"), stats.get("restatements")]:
        fail("refused", "calculation_receipt_does_not_match")
    return chain, events


class AnomalyReplay:
    """The Rust program `dsi-anomaly`, named by its path. It gets one file, no environment and no input."""

    tool = TOOL

    def __init__(self, program: str | Path) -> None:
        self._program = Path(program)

    async def calculate(self, cohort: Cohort, *, program_sha256: str) -> Calculation:
        if not self._program.is_absolute():
            fail("usage", "program_path_not_absolute")
        if _file_digest(self._program) != program_sha256:
            fail("drift", "calculator_changed")
        with tempfile.TemporaryDirectory(prefix="dsi-workflow-") as dir:
            tape = Path(dir) / "cohort.json"
            tape.write_bytes(cohort.data)
            code, out, last = await _run([str(self._program), "replay", str(tape)], dir)
        if _file_digest(self._program) != program_sha256:
            fail("drift", "calculator_changed")
        if code:
            said = _REFUSAL.search(last.decode("utf-8", "replace"))
            if said and EXIT.get(said[1]) == code:
                fail(said[1], said[2])
            fail("unavailable", "calculator_failed")
        result, events = check_output(out, last)
        return Calculation(self.tool, program_sha256, out, result, events)


# --- evidence -------------------------------------------------------------------------------------------------------------


def _timeline(events: Sequence[Json]) -> tuple[dict[str, dict[str, Json]], dict[str, int]]:
    """({subject: {tick: verdict}} in decision order, after the corrections that the program made itself; how many had no tick to correct)"""
    out: dict[str, dict[str, Json]] = {}
    lost: dict[str, int] = {}
    for e in events:
        ticks = out.setdefault(e["subject"], {})
        if e["kind"] == "verdict":
            ticks[e["at"]] = e
        elif e["at"] in ticks:
            after = e["after"] or {"category": "unknown", "cause": e["reason"], "providers": []}
            ticks[e["at"]] = {**ticks[e["at"]], "certainty": None, **{k: after[k] for k in ("category", "cause", "providers")}}
        else:
            lost[e["subject"]] = lost.get(e["subject"], 0) + 1
    return out, lost


def _said(v: Mapping[str, Any]) -> str:
    named = [("the cause is", v["cause"]), ("the providers are", ", ".join(v["providers"])), ("the certainty is", v["certainty"])]
    return ", ".join([f"the category is {v['category']}", *(f"{words} {x}" for words, x in named if x)])


def _runs(ticks: Mapping[str, Json]) -> list[tuple[str, str, Json]]:
    """(from, to, verdict), with equal neighbours as one period."""
    out: list[tuple[str, str, Json]] = []
    for at, v in ticks.items():
        if out and _said(out[-1][2]) == _said(v):
            out[-1] = (out[-1][0], at, v)
        else:
            out.append((at, at, v))
    return out


def source_id_of(result_digest: str, subject: str) -> str:
    return f"calculation.{digest([result_digest, subject])[:32]}"


def periods_of(events: Sequence[Json]) -> dict[str, list[Json]]:
    """{subject: [{from, to, category, cause, providers, certainty, provisional}]}, the same periods as in the passages."""
    return {
        subject: [
            {"from": a, "to": b, **{k: v[k] for k in ("category", "cause", "providers", "certainty")}, "provisional": v["provisional"]}
            for a, b, v in _runs(ticks)]
        for subject, ticks in _timeline(events)[0].items()}


def _passage(subject: str, ticks: Mapping[str, Json], lost: int, tool: str) -> str:
    network, name, metric = subject.split("|")
    runs = _runs(ticks)
    last, hidden = next(reversed(ticks.values())), max(0, len(runs) - MAX_CHANGES)
    out = [f"Result of the tested program {tool} for {name}, {metric}, on the network {network}."]
    if hidden:
        out.append(f"The passage leaves out {hidden} earlier periods.")
    out += [f"From {a} to {b} {_said(v)}." for a, b, v in runs[hidden:]]
    if lost:
        out.append(f"{lost} later corrections concern ticks that the program no longer had.")
    if last["provisional"]:
        out.append(f"At {last['at']} the result is provisional, because it rests on blocks that are not final.")
    if (level := last.get("last_valid")) is not None:
        out.append(f"The last level that independent sources agreed on is {level['value']} {level['unit']}, effective at {level['effective_at']}.")
    return "\n".join(out) + "\n"


def items_of(c: Calculation, cohort: Cohort, *, at: str) -> list[Json]:
    """One passage for each subject, with every word and figure from the output of the program."""
    end, items = utc_ms(cohort.end) or 0, []
    try:
        timeline, lost = _timeline(c.events)
        for subject, ticks in timeline.items():
            if subject.split("|")[0] != cohort.network or any((utc_ms(t) or end + 1) > end for t in ticks):
                fail("refused", "calculation_for_another_cohort")
            text = _passage(subject, ticks, lost.get(subject, 0), c.tool)
            citation = {
                "schema": "dsi.citation.v1", "kind": "document", "source_id": source_id_of(c.result_digest, subject),
                "revision": f"{c.tool}:{c.program_sha256}", "object_digest": sha256(c.output), "text_digest": sha256(text),
                "locator": {"start_char": 0, "end_char": len(text)},
            }
            evidence = {
                "schema": "dsi.evidence.v1", "id": f"evidence.{digest(citation)[:16]}", "kind": "computation", "trust": "deterministic",
                "admission": "admitted", "classification": "public", "summary": "Result of a tested Rust program on a synthetic cohort.",
                "content_digest": sha256(text), "citations": [citation], "produced_by": {"id": f"tool.{c.tool}", "role": "defi-researcher", "kind": "tool"},
                "produced_at": at, "parents": [],
            }
            items.append({"evidence": assert_contract("evidence", evidence), "text": text, "proposal": None, "subject": subject})
    except (KeyError, TypeError, ValueError, AttributeError):
        raise DsiError("refused", "calculation_malformed") from None
    if not items:
        fail("refused", "calculation_empty")
    return items
