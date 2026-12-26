"""Time and memory of asking a repository a question, on made-up repositories of several sizes.

Each number is a whole process, as a person runs it: start, load, search, verify from Git, print. The search belongs to
#121 and #119. The caller passes a command that takes one job as JSON in its last argument.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import is_digest, loads, seal
from ..core.errors import fail
from . import host
from .costs import percentile
from .made_up import Lcg, workspace
from .served import rounded
from .sheets import number, whole

REPO = "example/product"
SIZES = (500, 2000, 6000)
TERMS = (
    "cache reserve oracle price stale limit borrow supply market index record health factor ledger event window bridge vault epoch quorum relay shard digest cursor batch replay"
).split()
QUESTIONS = (
    "How does the cache treat a stale price?",
    "Which limit does the borrow market use for the reserve factor?",
    "Where does the ledger replay an event after a relay failure?",
    "What does `cacheReserve11` return?",
    "How is the oracle window chosen for a vault epoch?",
)
Job = Mapping[str, Any]
Run = Callable[[Job], Mapping[str, Any]]
"""Answers one job: answers (a digest), each_ms, timing, files, passages and peak_bytes. A job with `index` only builds the index."""


def corpus(files: int, seed: int = 11) -> dict[str, str]:
    """Made-up source files. The order of the draws is part of the result."""
    draw = Lcg(seed)

    def w() -> str:
        return TERMS[draw.below(len(TERMS))]

    out = {}
    for i in range(files):
        body = ""
        for _ in range(6):
            a, b = w(), w()
            body += f"/** The {w()} {w()} of a {w()} when the {w()} is {w()}. */\n"
            body += f"export function {a}{b.capitalize()}{draw.below(400)}({w()}Id, {w()}) {{\n"
            body += f"  const {w()}_{w()} = {draw.below(1000)};\n"
            body += f'  if (!{a}) throw new Error("{w()} {w()} missing");\n'
            body += f'  return {{ {b}: {draw.below(90)}, {w()}{w().capitalize()}: "{w()}" }};\n}}\n\n'
        out[f"src/{w()}/{w()}{i}.js"] = body
    return out


def process(command: Sequence[str], *, timeout_s: float = 900) -> Run:
    """A new process for each job. What it writes to its error stream is dropped, because it may name a path."""

    def run(job: Job) -> Mapping[str, Any]:
        try:
            done = subprocess.run([*command, json.dumps(job)], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout_s, check=False)
        except FileNotFoundError:
            fail("unavailable", "search_command_not_found")
        except (OSError, subprocess.TimeoutExpired):
            fail("failed", "search_command_failed")
        if done.returncode:
            fail("failed", "search_command_failed")
        said = loads(done.stdout)
        if not isinstance(said, Mapping):
            fail("failed", "bad_search_result")
        return said

    return run


def _statistics(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    wall, peak = [r["wall_ms"] for r in rows], [r.get("peak_bytes") for r in rows]
    return {"runs": len(rows), **_middle_and_tail(wall), "peak_mb": _megabytes(peak)}


def _middle_and_tail(values: Sequence[Any]) -> dict[str, Any]:
    return {"p50_ms": rounded(percentile(values, 50), 0), "p95_ms": rounded(percentile(values, 95), 0)}


def _megabytes(peaks: Sequence[Any]) -> Any:
    """One run without a number makes the peak unknown."""
    return rounded(max(peaks) / 1e6, 0) if peaks and all(map(number, peaks)) else None


def measure(run: Run, *, clone: Path, repo: str, revision: str, home: Path, warm: int = 20, cold: int = 3, plain: int = 3) -> dict[str, Any]:
    """plain: without the stored word index. cold: the first question after it was removed. warm: a later question."""
    if not all(whole(n) and n > 0 for n in (warm, cold, plain)):
        fail("usage", "bad_count")
    cache = home / "code-index" / f"{repo.replace('/', '__', 1)}.search"

    def ask(questions: Sequence[str], **more: Any) -> dict[str, Any]:
        started = time.perf_counter()
        said = run({"clone": str(clone), "repo": repo, "revision": revision, "home": str(home), "questions": list(questions), **more})
        row = {**said, "wall_ms": (time.perf_counter() - started) * 1000}
        if not is_digest(row.get("answers")):
            fail("failed", "answers_not_reported")
        return row

    def question(i: int) -> list[str]:
        return [QUESTIONS[i % len(QUESTIONS)]]

    def first(i: int) -> dict[str, Any]:
        shutil.rmtree(cache, ignore_errors=True)
        return ask(question(i))

    # One after the other, because two at once would share the processor.
    without = [ask(question(i), use_cache=False) for i in range(plain)]
    colds = [first(i) for i in range(cold)]
    warms = [ask(question(i)) for i in range(warm)]
    pairs = [(row, without[i]) for rows in (colds, warms) for i, row in enumerate(rows[:plain])]
    many = ask([QUESTIONS[i % len(QUESTIONS)] for i in range(50)])
    if len(many.get("each_ms") or ()) != 50:
        fail("failed", "questions_lost")
    settled = many["each_ms"][5:]  # the first questions also pay for loading
    phases = {name for row in warms for name in row.get("timing") or {}}
    return {
        "files": warms[0].get("files"),
        "passages": warms[0].get("passages"),
        "answers_that_differ": sum(row["answers"] != base["answers"] for row, base in pairs),
        "without_word_index": _statistics(without),
        "first_question": _statistics(colds),
        "later_question": _statistics(warms),
        "same_process": {"runs": len(settled), **_middle_and_tail(settled), "peak_mb": _megabytes([many.get("peak_bytes")])},
        "later_question_phases_p50_ms": {k: rounded(percentile([r["timing"][k] for r in warms if k in (r.get("timing") or {})], 50), 0) for k in sorted(phases)},
        "word_index_bytes": sum(f.stat().st_size for f in cache.iterdir()) if cache.is_dir() else None,
    }


def _document(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    here = host.describe()
    return seal({"schema": "dsi.search-bench.v1", "machine": {"cpu": here["cpu"], "cpus": here["cpus"]}, "model": None, "rows": list(rows)})


def made_up(run: Run | None, sizes: Sequence[int] = SIZES, **counts: int) -> dict[str, Any]:
    if run is None:
        fail("unavailable", "no_search_connected")
    if not all(whole(n) and n > 0 for n in sizes):
        fail("usage", "bad_count")
    rows = []
    for size in sizes:
        with workspace(corpus(size)) as place:
            run({"clone": str(place.clone), "repo": REPO, "revision": place.revision, "home": str(place.home), "index": True})
            rows.append({"corpus": "made up", **measure(run, clone=place.clone, repo=REPO, revision=place.revision, home=place.home, **counts)})
    return _document(rows)


def existing(run: Run | None, *, clone: Path, repo: str, revision: str, home: Path, **counts: int) -> dict[str, Any]:
    """An existing clone with an existing index. The clone is only read."""
    if run is None:
        fail("unavailable", "no_search_connected")
    row = measure(run, clone=clone.resolve(), repo=repo, revision=revision, home=home.resolve(), **counts)
    return _document([{"corpus": repo.rpartition("/")[2], "revision": revision, **row}])
