"""Six classes of data that must not mix, and an audit of who can read what.

The audit asks the real path rules of the index, intake, planning and question commands, and then scans every file
that they let through. Those readers belong to the runtime, which this package never imports: the caller connects
them. A reader that is not connected is `unavailable`, and that is a problem in the report, never a pass.

The audit cannot see a private store; for private cases it reports `not_auditable_here`.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from ..core.canonical import digest, seal
from .contamination import features, resemblance, scan
from .values import in_order

Json = dict[str, Any]


def _zone(where: str, reader: str, counts_for: str) -> Json:
    return {"where": where, "readers": [reader], "counts_for": counts_for}


# readers: which use may read the class. `regression` runs a system on the public cases; it never returns the answer to it.
ZONES: Mapping[str, Json] = MappingProxyType(
    {
        "public-development": _zone("evaluation/protocol/benchmark/", "regression", "regression only, never blind evidence"),
        "calibration": _zone("private store of the evaluator, not present", "calibration", "thresholds; a case used here leaves the evaluation set"),
        "private-evaluation": _zone("store of the custodian; this repository has opaque commitments only", "evaluator", "qualification, once"),
        "verified-experience": _zone("DSI_HOME memory store", "retrieval", "nothing; refused when it comes from a case"),
        "retrieval-context": _zone("code index and signed research release", "retrieval", "nothing"),
        "expected-results": _zone("any eval-answers directory, or the custodian", "evaluator", "scoring after a run is sealed"),
    }
)
USES = ("retrieval", "training", "regression", "calibration", "evaluator")


def may_read(use: str, zone: str) -> bool:
    """Fails closed for an unknown class or use. Training may read none of them without a rights decision (#33)."""
    return use in USES and use != "training" and zone in ZONES and use in ZONES[zone]["readers"]


_ANSWERS = re.compile(r"(?:^|/)eval[-_]answers/|(?:^|/)answer-key[^/]*\Z", re.IGNORECASE)
_PRIVATE = re.compile(r"(?:^|/)(?:heldout|held-out|holdout|blind)/|^tools/intel/(?:bench|replay/data)/", re.IGNORECASE)  # the second part is the website's own evaluation set
_PUBLIC = re.compile(r"^(?:test/)?evaluation/", re.IGNORECASE)


def zone_of(path: str) -> str | None:
    """The class of a repository path, or None for ordinary source."""
    if _ANSWERS.search(path):
        return "expected-results"
    if _PRIVATE.search(path):
        return "private-evaluation"
    return "public-development" if _PUBLIC.search(path) else None


# The readers of the runtime -----------------------------------------------------------------------------------------

# Gives the paths, out of these, that the reader can open. It must call the reader's own rule, so that a gap closes here when it is closed there.
Reader = Callable[[Sequence[str]], set[str]]
PATH_READERS = ("code-index", "knowledge-and-memory", "planning")
READER_NAMES = (*PATH_READERS, "ask-path-search")
UNCONNECTED: Mapping[str, Reader | None] = MappingProxyType(dict.fromkeys(READER_NAMES))


class Search(Protocol):
    """The search of the question command, limited to one path. It returns the paths that it cites."""

    def __call__(self, *, clone: Path, revision: str, path: str, question: str) -> set[str]: ...


@contextmanager
def probe_repository(texts: Mapping[str, str]) -> Iterator[tuple[Path, str]]:
    """A temporary Git repository with these files, and its revision."""
    with tempfile.TemporaryDirectory(prefix="dsi-probe-") as made:
        folder = Path(made).resolve()
        settings = ("user.name=probe", "user.email=probe@example.invalid", "commit.gpgsign=false", "core.ignorecase=false")
        options = [part for setting in settings for part in ("-c", setting)]

        def git(*arguments: str) -> str:
            return subprocess.run(["git", "-C", str(folder), *options, *arguments], capture_output=True, text=True, check=True).stdout.strip()

        git("init", "-q")
        for path, content in texts.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(content, encoding="utf-8")
        git("add", "-f", ".")
        git("commit", "-qm", "probe")
        yield folder, git("rev-parse", "HEAD")


def asked(search: Search) -> Reader:
    """What the question command really serves: a measurement, because that command has no exported rule to call.

    A temporary repository gets one invented file at each path, and the real search is asked for it.
    """

    def served(paths: Sequence[str]) -> set[str]:
        with probe_repository(dict.fromkeys(paths, "The expected answer is synthetic forty two.\n")) as (clone, revision):
            return {p for p in paths if p in search(clone=clone, revision=revision, path=p, question="expected answer")}

    return served


# The audits ---------------------------------------------------------------------------------------------------------

# Spellings to try besides the paths of the revision.
PROBES = (
    "evaluation/protocol/benchmark/tasks.v1.json",
    "test/evaluation/runner/runner.test.mjs",
    "docs/eval-answers/a.md",
    "src/x/Heldout/case.json",
    "x/blind/y.md",
    "x/answer-key.json",
)


def audit_readers(paths: Sequence[str], readers: Mapping[str, Reader | None]) -> dict[str, Json]:
    """Evaluation paths that a reader lets through. For a reader that is not connected, `readable` is None and not 0."""
    mine = in_order({p for p in (*paths, *PROBES) if zone_of(p) is not None})
    report: dict[str, Json] = {}
    for name, reader in readers.items():
        if reader is None:
            report[name] = {"checked": 0, "readable": None, "zones": [], "examples": [], "status": "unavailable"}
            continue
        served = reader(mine)
        found = [p for p in mine if p in served]
        report[name] = {"checked": len(mine), "readable": len(found), "zones": in_order({zone for p in found if (zone := zone_of(p))}), "examples": found[:3]}
    return report


def _served(paths: Sequence[str], readers: Mapping[str, Reader | None]) -> set[str]:
    """Paths that ordinary retrieval can serve. While a reader is unknown, every path outside the evaluation classes counts as served."""
    known = [readers.get(name) for name in PATH_READERS]
    found = set() if all(known) else {p for p in paths if zone_of(p) is None}
    return found.union(*(reader(paths) for reader in known if reader))


def audit_content(files: Sequence[Mapping[str, str]], *, cases: Any, answers: Any, readers: Mapping[str, Reader | None]) -> Json:
    """Files that ordinary retrieval can serve, scanned for tasks, answers and markers. files: [{path, text}]"""
    served = _served([f["path"] for f in files], readers)
    documents = [{"id": f["path"], "text": f["text"]} for f in files if f["path"] in served and f["text"].strip()]
    report = scan(cases=cases, answers=answers, corpora=documents)
    return {"scanned_files": len(documents), "clean": report["clean"], "findings": report["findings"], "scan_digest": report["digest"]}


def hidden_siblings(cases: Sequence[Mapping[str, Any]]) -> list[Json]:
    """Pairs of cases in one class that resemble each other. They are siblings: one family, not two proofs."""
    known, found = [(c, features(c)) for c in cases], []
    for i, (a, fa) in enumerate(known):
        for b, fb in known[i + 1 :]:
            if a["family"] != b["family"] and (alike := resemblance(fa, fb)):
                found.append({"a": a["id"], "b": b["id"], "codes": [code for code, _ in alike]})
    return found


def exposure_report(*, revision: str, files: Sequence[Mapping[str, str]], cases: Any, answers: Any, readers: Mapping[str, Reader | None] = UNCONNECTED) -> Json:
    """A sealed report. A reader without an exclusion, and a reader that nobody could ask, are both problems."""
    readers = {**UNCONNECTED, **readers}
    audited = audit_readers([f["path"] for f in files], readers)
    content = audit_content(files, cases=cases, answers=answers, readers=readers)
    siblings = hidden_siblings(cases)
    problems = [f"reader_without_exclusion:{name}" for name, r in audited.items() if r["readable"]]
    problems += [f"reader_unavailable:{name}" for name, r in audited.items() if r["readable"] is None]
    if not content["clean"]:
        problems.append("evaluation_text_in_corpus")
    if siblings:
        problems.append("families_not_independent")
    return seal(
        {
            "schema": "dsi.exposure-report/1",
            "revision": revision,
            "paths_digest": digest(in_order(f["path"] for f in files)),
            "readers": audited,
            "content": content,
            "hidden_siblings": siblings,
            "private_cases": "not_auditable_here",
            "problems": problems,
        }
    )
