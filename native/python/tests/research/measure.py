"""Time at a fixed and at doubled size for intake, release, graph, memory and research gaps, with synthetic data.

    python tests/research/measure.py             every part, in the port
    python tests/research/measure.py --compare   memory and research in the port and in the reference of DSI_LEGACY_REPO

It proves no limit. It gives a later run on the same machine something to compare with.
"""

from __future__ import annotations

import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).parents[2]), str(Path(__file__).parents[1])]

from intake.intake_support import bundle, make_export, make_xlsx, parse
from memory.memory_support import NONE, submission
from memory.release_channel import HOUR, USE, Channel
from research.research_support import ALL, AT
from samples import sample

from dsi_intelligence.core.canonical import digest, pretty
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.intake.importer import import_export, list_candidates
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.intake.zip import read_zip
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.store import Memory, open_memory
from dsi_intelligence.protocols.graph_synthetic import scaled_graph
from dsi_intelligence.protocols.graph_view import as_of_graph
from dsi_intelligence.research.gaps import find_gaps
from dsi_intelligence.research.queue import open_queue
from dsi_intelligence.research.snapshot import diff_snapshots

Row = dict[str, Any]


def timed(fn: Callable[[], Any]) -> tuple[float, Any]:
    start = time.perf_counter()
    value = fn()
    return (time.perf_counter() - start) * 1000, value


def times(fn: Callable[[], Any], runs: int) -> list[float]:
    return [timed(fn)[0] for _ in range(runs)]


def median(fn: Callable[[], Any], runs: int) -> float:
    return round(statistics.median(times(fn, runs)), 1)


def intake(base: Path, files: int) -> Row:
    def note(i: int) -> str:
        return f"# Note {i}\n\n" + "\n\n".join(f"Sentence {j} of note {i} talks about synthetic limits." for j in range(200))

    def book(i: int) -> bytes:
        return make_xlsx([{"title": "Limits", "rows": [[f"limit {i}.{r}", "synthetic note about one limit", r] for r in range(200)]}])

    # Every tenth file is a workbook, which is much larger once it is unpacked.
    members: list[Row] = [
        {"path": f"n{i}.md", "data": note(i)} if i % 10 else {"path": f"n{i}.xlsx", "data": book(i), "tabs": {"Limits": {"disposition": "import"}}}
        for i in range(files)
    ]
    manifest, store = make_export(members)["manifest"], open_store(base / "research")
    stored = sum(m["bytes"] for m in manifest["members"])
    expanded = sum(sum(e.size for e in read_zip(m["data"])) if m["path"].endswith(".xlsx") else len(m["data"]) for m in members)
    ms, _ = timed(lambda: import_export(store=store, parse=parse, **bundle(members)))
    passages = list_candidates(store)
    return {
        "files": files, "stored_mb": round(stored / 1e6, 1), "expanded_mb": round(expanded / 1e6, 1), "passages": len(passages), "import_ms": round(ms, 1),
        "expanded_mb_per_s": round(expanded / 1e3 / ms, 1), "input": digest([m["sha256"] for m in manifest["members"]]),
        "output": digest([p["passage_digest"] for p in passages]),
    }


def release(base: Path, records: int, runs: int) -> Row:
    ch = Channel(base)
    rs = ch.ready({f"f{i}.md": f"Synthetic passage number {i} about limits." for i in range(records)})
    view_ms, notice = median(lambda: ch.store.view(**USE), runs), ch.notice(rs[0]["record_id"])
    ch.time += HOUR // 60
    applied, _ = timed(lambda: ch.store.apply_notice(notice))
    after, view = timed(lambda: ch.store.view(**USE))
    return {
        "records": records, "view_ms": view_ms, "notice_ms": round(applied, 1), "next_view_ms": round(after, 1),
        "still_served": sum(p["id"] == rs[0]["record_id"] for p in view["passages"]), "input": digest([r["data"]["passage_digest"] for r in rs]),
        "output": digest([p["digest"] for p in view["passages"]]),
    }


def graph(copies: int, runs: int) -> Row:
    g, day = scaled_graph(copies), "2026-01-20T00:00:00Z"
    ask = lambda: as_of_graph(g, at=day, known_at=day)
    return {"relations": len(g["relations"]), "view_ms": median(ask, runs), "input": digest(g), "output": digest([r["id"] for r in ask()["relations"]])}


def experience(i: int) -> Row:
    body = {"statement": "A statement.", "rationale": "A reason.", "rejected_options": [], "citations": [sample("citation")]}
    return {
        "schema": "dsi.experience.v1", "id": f"exp.n{i}", "kind": "decision", "task_id": f"task.n{i}", "repo": "example/synthetic",
        "proposed_by": {"id": "actor.model"}, "scope": ["src/a.mjs"], "counterevidence": ["None found."], "valid_from": "2026-01-03T00:00:00Z",
        "review_expires_at": "2027-01-01T00:00:00Z", "supersedes": None, "parents": [], "body": body,
    }


def empty_memory(base: Path) -> Memory:
    return open_memory(
        simulated=True, attempts=base / "a", verified=base / "v", watermarks=base / "w", impact=create_impact_map(), exclusion=NONE,
        revocations=lambda: {"sequence": 1, "withdrawn": []}, now=lambda: utc_ms("2026-01-10T00:00:00Z") or 0,
    )


QUESTION = {"as_of": "2026-02-01T00:00:00Z"}
REPLAY = {**QUESTION, "replay": {"task_id": "task.n0", "base_sha": "0" * 40}}


def memory(base: Path, entries: int, runs: int) -> Row:
    m, given = empty_memory(base), [experience(i) for i in range(entries)]
    for x in given:
        m.admit(**submission(x))
    hits = m.lookup(**REPLAY)["hits"]
    return {
        "entries": entries, "lookup_ms": median(lambda: m.lookup(**QUESTION), runs), "replay_ms": median(lambda: m.lookup(**REPLAY), runs),
        "left_out": entries - len(hits), "input": digest([digest(x) for x in given]), "output": digest([h["id"] for h in hits]),
    }


def snapshots(sources: int) -> tuple[Row, Row]:
    """Two snapshots of which one source in a hundred changed."""

    def source(i: int, version: str) -> Row:
        return {
            "id": f"s{i}", "record_id": f"doc.s{i}", "protocol_id": "example", "title": f"Title {i}", "url": None, "first_party": True,
            "upstream_group": f"group-{i}", "version": version, "digest": digest(f"{i} {version}"), "published_at": None,
            "retrieved_at": "2026-01-02T00:00:00Z", "last_verified_at": None, "rights": {"status": "cleared", "expires_at": None},
            "facts": [{"subject": f"p{i}", "name": "fee", "value": int(version)}],
        }

    def snap(day: int, changed: float) -> Row:
        listed = [source(i, "2" if i < changed else "1") for i in range(sources)]
        return {"schema": "dsi.source-snapshot.v1", "id": f"snapshot.d{day}", "taken_at": f"2026-01-0{day}T00:00:00Z", "sources": listed}

    return snap(3, 0), snap(4, sources / 100)


def research(sources: int, runs: int) -> Row:
    a, b = snapshots(sources)
    ms = median(lambda: diff_snapshots(a, b), runs)
    return {
        "sources": sources, "changed": sources / 100, "diff_ms": ms, "ms_per_1000": round(ms * 1000 / sources, 1), "input": digest([a, b]),
        "output": digest(diff_snapshots(a, b)),
    }


def measure(size: float = 1, runs: int = 9) -> Row:
    """size: 1 is the documented size. Every part runs at this size and at twice this size."""

    def twice(n: int, part: Callable[..., Row], *more: int) -> list[Row]:
        out = []
        for k in (1, 2):
            with tempfile.TemporaryDirectory() as base:
                out.append(part(Path(base), max(1, round(n * size)) * k, *more))
        return out

    return {
        "schema": "dsi.research-measure.v1", "python": platform.python_version(), "cpu": platform.processor() or platform.machine(), "runs": runs,
        "intake": twice(100, intake), "release": twice(200, release, runs), "graph": twice(50, lambda _, n, r: graph(n, r), runs),
        "memory": twice(200, memory, runs), "research": twice(1000, lambda _, n, r: research(n, r), runs),
    }


# Both implementations on the same input


def summary(samples: list[float], handled: int) -> Row:
    """samples in milliseconds, each for this many handled items."""
    ordered = sorted(samples)
    at = lambda q: round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 2)
    return {"p50_ms": at(0.5), "p95_ms": at(0.95), "per_second": round(len(samples) * handled * 1000 / sum(samples))}


def sampled(base: Path, part: str, n: int, runs: int) -> dict[str, list[float]]:
    """The times of the port for one part. The reference does the same work below."""
    if part == "memory":
        m, given = empty_memory(base), [submission(experience(i)) for i in range(n)]
        admitted = [timed(lambda x=x: m.admit(**x))[0] for x in given]
        return {"admit": admitted, "lookup": times(lambda: m.lookup(**QUESTION), runs), "replay": times(lambda: m.lookup(**REPLAY), runs)}
    a, b = snapshots(n)
    diff = diff_snapshots(a, b)
    ask = lambda: find_gaps(diff=diff, snapshot=b, answered=ALL, at=AT)
    q = open_queue(dir=base / "q", watermark=base / "m" / "q.json", withdrawn=lambda: [])
    found = ask()
    return {
        "diff": times(lambda: diff_snapshots(a, b), runs), "gaps": times(ask, runs), "submit": [timed(lambda: q.submit(found, at=AT))[0]],
        "repeat": times(lambda: q.submit(found, at=AT), runs),
    }


_JS = """
import { readFileSync } from "node:fs";
const { root, base, part, runs, given } = JSON.parse(readFileSync(0, "utf8")), load = (f) => import(`${root}/src/${f}.mjs`);
const { openMemory } = await load("memory/store"), { createImpactMap } = await load("knowledge/release/impact"), { exclusionList } = await load("knowledge/release/exclusion");
const { diffSnapshots } = await load("research/snapshot"), { findGaps } = await load("research/gaps"), { openQueue } = await load("research/queue");
const timed = (fn) => { const t = performance.now(); fn(); return performance.now() - t; }, times = (fn) => Array.from({ length: runs }, () => timed(fn));
let out;
if (part === "memory") {
  const m = openMemory({ simulated: true, attempts: `${base}/a`, verified: `${base}/v`, watermarks: `${base}/w`, impact: createImpactMap(), revocations: () => ({ sequence: 1, withdrawn: [] }), exclusion: exclusionList({ version: "none" }), now: () => Date.parse("2026-01-10T00:00:00Z") });
  out = { admit: given.submissions.map((x) => timed(() => m.admit(x))), lookup: times(() => m.lookup(given.question)), replay: times(() => m.lookup(given.replay)) };
} else {
  const [a, b] = given.snapshots, diff = diffSnapshots(a, b), ask = () => findGaps({ diff, snapshot: b, answered: given.answered, at: given.at }), found = ask();
  const q = openQueue({ dir: `${base}/q`, watermark: `${base}/m/q.json`, withdrawn: () => [] }), submit = () => q.submit(found, { at: given.at });
  out = { diff: times(() => diffSnapshots(a, b)), gaps: times(ask), submit: [timed(submit)], repeat: times(submit) };
}
process.stdout.write(JSON.stringify({ samples: out, peak_kb: process.resourceUsage().maxRSS }));
"""


def _reference(base: str, part: str, n: int, runs: int) -> Row:
    given = (
        {"submissions": [submission(experience(i)) for i in range(n)], "question": QUESTION, "replay": REPLAY} if part == "memory"
        else {"snapshots": snapshots(n), "answered": ALL, "at": AT}
    )
    data = json.dumps({"root": os.environ["DSI_LEGACY_REPO"], "base": base, "part": part, "runs": runs, "given": given})
    r = subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", _JS], input=data.encode(), capture_output=True, check=True)
    return json.loads(r.stdout)


def _port(base: str, part: str, n: int, runs: int) -> Row:
    r = subprocess.run([sys.executable, __file__, "--part", base, part, str(n), str(runs)], capture_output=True, check=True)
    return json.loads(r.stdout)


def compare(size: float = 1, runs: int = 30) -> list[Row]:
    """Each row is one part at one size in a process of its own, so the peak memory belongs to that part alone."""
    out = []
    for part, n in (("memory", 200), ("research", 1000)):
        for k in (1, 2):
            count = max(1, round(n * size)) * k
            for name, work in (("reference", _reference), ("port", _port)):
                with tempfile.TemporaryDirectory() as base:
                    r = work(base, part, count, runs)
                changed = max(1, count // 100)
                handled = {"admit": 1, "diff": count, "gaps": count, "submit": changed, "repeat": changed}
                shown = {op: summary(s, handled.get(op, 1)) for op, s in r["samples"].items()}
                out.append({"part": part, "size": count, "in": name, "peak_mb": round(r["peak_kb"] / 1024), **shown})
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["--part"]:
        base, part, n, runs = sys.argv[2:]
        samples = sampled(Path(base), part, int(n), int(runs))
        print(json.dumps({"samples": samples, "peak_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}))
    else:
        sys.stdout.write(pretty(compare() if sys.argv[1:] == ["--compare"] else measure()))
