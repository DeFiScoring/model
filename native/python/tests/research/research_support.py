"""Synthetic snapshots, queues and decisions for the tests of research gaps."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from samples import sample

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.protocols.asof import as_of
from dsi_intelligence.protocols.synthetic import synthetic_aave_v3_core
from dsi_intelligence.research import command
from dsi_intelligence.research.gaps import find_gaps
from dsi_intelligence.research.questions import QUESTIONS
from dsi_intelligence.research.queue import closure_subject, open_queue
from dsi_intelligence.research.snapshot import diff_snapshots

AT, ALL = "2026-02-01T00:00:00Z", [q["id"] for q in QUESTIONS]


def refused(code: str, fn: Any, *a: Any, **k: Any) -> DsiError:
    with pytest.raises(DsiError) as e:
        fn(*a, **k)
    assert e.value.code == code
    return e.value


def src(id: str, **o: Any) -> dict[str, Any]:
    return {
        "id": id, "record_id": f"doc.{id}", "protocol_id": "aave-v3", "title": f"Title of {id}", "url": f"https://example.org/{id}", "first_party": True,
        "upstream_group": f"group-{id}", "version": "1", "digest": digest(id), "published_at": "2026-01-01T00:00:00Z",
        "retrieved_at": "2026-01-02T00:00:00Z", "last_verified_at": "2026-01-02T00:00:00Z", "rights": {"status": "cleared", "expires_at": None},
        "facts": [], **o,
    }


def v2(id: str, **o: Any) -> dict[str, Any]:
    return src(id, **{"version": "2", "digest": digest(f"{id} v2"), **o})


def snap(sources: list[dict[str, Any]], n: int = 3) -> dict[str, Any]:
    return {"schema": "dsi.source-snapshot.v1", "id": f"snapshot.s{n}", "taken_at": f"2026-01-{n:02d}T00:00:00Z", "sources": sources}


def diff(a: list[Any], b: list[Any], withdrawn: Any = ()) -> dict[str, Any]:
    return diff_snapshots(snap(a), snap(b, 4), withdrawn=withdrawn)


def gaps_of(a: list[Any], b: list[Any], **o: Any) -> list[dict[str, Any]]:
    return find_gaps(**{"diff": diff(a, b, o.get("withdrawn", ())), "snapshot": snap(b, 4), "answered": ALL, "at": AT, **o})


def view(dossier: Any = None, **o: Any) -> dict[str, Any]:
    return as_of(dossier or synthetic_aave_v3_core(), **{"block": 300, "known_at": "2026-01-20T00:00:00Z", **o})


def queue(base: Path, gone: list[str] | None = None, **o: Any) -> SimpleNamespace:
    """A queue on synthetic stores. Changing gone changes what is withdrawn now."""
    gone = [] if gone is None else gone
    given = {"withdrawn": lambda: gone, "released": lambda _: True, "simulated": True, **o}
    return SimpleNamespace(base=base, gone=gone, q=open_queue(dir=base / "queue", watermark=base / "marks" / "q.json", **given))


def approve(gap: dict[str, Any], record_ids: list[str], **o: Any) -> dict[str, Any]:
    subject = {"kind": "evidence", "digest": digest(closure_subject(gap, record_ids))}
    return sample("decision", **{"kind": "review", "subject": subject, "decided_at": "2026-01-31T00:00:00Z", "expires_at": "2026-03-01T00:00:00Z", **o})


def closing(gap: dict[str, Any], record_ids: list[str], **o: Any) -> dict[str, Any]:
    return {"gap_id": gap["id"], "record_ids": record_ids, "decision": approve(gap, record_ids, **o), "at": AT}


def types(gaps: list[dict[str, Any]]) -> list[str]:
    return [g["type"] for g in gaps]


def put(folder: Path, name: str, value: Any) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps(value))
    return str(folder / f"{name}.json")


def run_command(argv: list[str], home: Path, signal: Any = None) -> SimpleNamespace:
    """Runs the command in this process with its state in home."""
    out: list[str] = []
    io = SimpleNamespace(out=out.append, err=out.append, env={"DSI_HOME": str(home)}, signal=signal)
    code = asyncio.run(command.run(argv, io))
    return SimpleNamespace(code=code, text="".join(out), r=json.loads("".join(out)))
