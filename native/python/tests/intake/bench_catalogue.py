"""Measure the offline operator workflow using synthetic documents and paired folder observations.

Run from native/python with python -m tests.intake.bench_catalogue COUNT.
"""

from __future__ import annotations

import json
import resource
import sys
import time
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.times import iso
from dsi_intelligence.intake.importer import list_candidates, resolve_citation
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.prepare import rights_report

from .intake_support import command

FAMILIES = ("protocol", "risk", "architecture", "scientific")
OBSERVED = "2026-01-03T00:00:00Z"


def measured[T](times: dict[str, float], name: str, run: Callable[[], T]) -> T:
    start = time.perf_counter_ns()
    result = run()
    times[name] = round((time.perf_counter_ns() - start) / 1_000_000, 3)
    return result


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value), "utf-8")


def bench(count: int, root: Path) -> dict[str, Any]:
    home, drop, capture = root / "home", root / "drop", root / "observation.json"
    drop.mkdir()
    items = []
    for i in range(count):
        family = FAMILIES[i % len(FAMILIES)]
        file = drop / f"{family}-{i}.md"
        data = (f"Synthetic evidence for fictional {family} case {i}.\n" * 7).encode()
        file.write_bytes(data)
        items.append({"id": f"fixture-{i}", "name": file.name, "kind": "file", "revision": "fixture-v1", "bytes": len(data), "sha256": sha256(data)})
    observation = {"complete": True, "child_count": count, "items": items}
    capture_value = {
        "schema": "dsi.drive-folder-export.v1", "root_id": "fixture-root", "captured_at": OBSERVED,
        "before": {"fixture-root": observation}, "after": {"fixture-root": observation},
    }
    write_json(capture, capture_value)
    times: dict[str, float] = {}
    captured = measured(times, "initial_catalogue", lambda: command(home, "catalog", capture)[2])
    if captured["items"] != count:
        raise RuntimeError("synthetic capture did not reconcile")
    write_json(capture, {**capture_value, "captured_at": "2026-01-04T00:00:00Z"})
    replayed = measured(times, "unchanged_catalogue", lambda: command(home, "catalog", capture)[2])
    if replayed["status"] != "duplicate":
        raise RuntimeError("an unchanged capture must not append a revision")
    measured(times, "verified_inventory", lambda: command(home, "inventory", drop, "--exported-by", "fixture-exporter", "--bind-catalog"))
    command(home, "review")
    template = json.loads((home / "research" / "review-template.json").read_bytes())
    draft = json.loads((home / "research" / "draft-manifest.json").read_bytes())
    paths = {m["source_key"]: m["path"] for m in draft["members"]}
    for item in template["items"]:
        family = paths[item["source_key"]].split("-")[0]
        item.update(
            disposition="import", reason="Synthetic parser fixture", family=family,
            attribution={"author": "Fixture", "publisher": "Fixture", "published_at": OBSERVED, "licence": None},
        )
    review = root / "review.json"
    write_json(review, {**template, "reviewer": "fixture-reviewer", "decided_at": iso(time.time() * 1000)})
    command(home, "decide", review)
    imported = measured(times, "restricted_import", lambda: command(home, "import", drop, "--approved")[2])
    store = open_store(home / "research")
    candidates = measured(times, "list_candidates", lambda: list_candidates(store))
    if imported["counts"]["candidate"] != count or len(candidates) != count:
        raise RuntimeError("a synthetic candidate did not survive its approved import")
    verified = measured(times, "resolve_citations", lambda: sum(resolve_citation(store, c["citation"]) == c["text"] for c in candidates))
    rights = rights_report(candidates=candidates, grants=[], purpose="research", audience="internal", at=OBSERVED)
    changed = deepcopy(capture_value)
    changed["captured_at"] = "2026-01-05T00:00:00Z"
    del changed["before"]["fixture-root"]["items"][0]
    changed["before"]["fixture-root"]["child_count"] -= 1
    write_json(capture, changed)
    command(home, "catalog", capture)
    survivors = list_candidates(store)
    if verified != count or len(survivors) != count - 1:
        raise RuntimeError("synthetic citation or withdrawal coverage was incomplete")
    return {
        "evidence_class": "synthetic", "input_files": count, "input_bytes": sum(item["bytes"] for item in items),
        "private_store_bytes": sum(p.stat().st_size for p in home.rglob("*") if p.is_file()),
        "stages_ms": times, "candidates": len(candidates), "resolved_citations": verified,
        "visible_after_one_withdrawal": len(survivors), "coverage_by_use": rights["totals"],
        "parent_peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "largest_child_peak_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
    }


if __name__ == "__main__":
    size = int(sys.argv[1])
    if not 1 <= size <= 1000:
        raise SystemExit("fixture count must be between 1 and 1000")
    with TemporaryDirectory(prefix="dsi-synthetic-intake-") as work:
        print(json.dumps(bench(size, Path(work)), sort_keys=True))
