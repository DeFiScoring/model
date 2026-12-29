"""Inventory of a downloaded research folder: what is there, what changed since the last time, and which exports that the issues
name are still missing. Pure: the caller reads the files and keeps the result private.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict, deque
from collections.abc import Mapping
from typing import Any

import regex

from ...core.canonical import digest, sha256, u16
from ...core.errors import refuse
from ...core.kit import evaluation_contents, evaluation_path
from ...core.times import is_utc
from ..jstext import stringify, trim
from ..manifest import MANIFEST_SCHEMA, check_manifest
from ..zip import unsafe_path
from .snapshot import source_key

Record = dict[str, Any]
_NOT_LETTERS = regex.compile(r"[^\p{L}\p{N}]+")
_EXT = re.compile(r"\.(?:docx|xlsx|csv|md|markdown|txt|pdf|json|jsonl|zip)\Z", re.IGNORECASE | re.ASCII)
_KIND = {
    "xlsx": ("xlsx",), "csv": ("csv",), "zip": ("zip",), "text": ("md", "markdown", "txt"), "document": ("docx", "md", "markdown", "txt"),
}


def _title_of(path: str) -> str:
    """A download can change punctuation and add an extension, so only letters and digits of the title count."""
    name = _EXT.sub("", path.split("/")[-1])
    return trim(_NOT_LETTERS.sub(" ", unicodedata.normalize("NFKC", name).lower()))


def _ext_of(path: str) -> str:
    m = _EXT.search(path)
    return m[0][1:].lower() if m else ""


def take_inventory(files: Mapping[str, bytes], *, captured_at: str) -> Record:
    """files: path -> bytes."""
    if not is_utc(captured_at):
        refuse("captured_at", "UTC time required")
    entries = [{"path": p, "bytes": len(b), "sha256": sha256(b)} for p, b in sorted(files.items(), key=lambda f: u16(f[0]))]
    return {"schema": "dsi.folder-inventory.v1", "captured_at": captured_at, "entries": entries, "digest": digest(entries)}


def compare_inventories(before: Record | None, now: Record) -> Record:
    """Every file of both inventories gets exactly one status. A moved file is a proposal for a reviewer and is never assumed."""
    old = {e["path"]: e for e in (before["entries"] if before else [])}
    paths = {e["path"] for e in now["entries"]}
    gone = {p: e for p, e in old.items() if p not in paths}
    moved: dict[str, deque[str]] = defaultdict(deque)
    for p, e in gone.items():
        moved[e["sha256"]].append(p)
    lines, by_digest = [], defaultdict(list)
    for e in now["entries"]:
        path, sha = e["path"], e["sha256"]
        by_digest[sha].append(path)
        if path in old:
            lines.append({"path": path, "status": "unchanged" if old[path]["sha256"] == sha else "changed"})
        elif moved.get(sha):
            source = moved[sha].popleft()
            del gone[source]
            lines.append({"path": path, "status": "possible_rename", "from": source})
        else:
            lines.append({"path": path, "status": "added"})
    lines += [{"path": p, "status": "missing"} for p in gone]
    counts: dict[str, int] = {}
    for line in lines:
        counts[line["status"]] = counts.get(line["status"], 0) + 1
    return {"lines": lines, "counts": counts, "duplicates": [p for p in by_digest.values() if len(p) > 1]}


_FOUND = "found_revision_unconfirmed"


def _required_line(r: Record, by_title: Mapping[str, list[Record]]) -> Record:
    hits = by_title.get(_title_of(r["title"]), [])
    usable = [e for e in hits if _ext_of(e["path"]) in _KIND[r["kind"]]]
    status = "missing" if not hits else "unusable_format" if not usable else "ambiguous" if len({e["sha256"] for e in usable}) > 1 else _FOUND
    return {**{k: r[k] for k in ("id", "title", "kind", "modified_on", "issues")}, "status": status, "paths": [e["path"] for e in usable]}


def check_required(required: Record, inventory: Record) -> Record:
    """One line for each export that the issues name.

    A file with the right title proves the title only. Whether it is the revision that the issue means stays open, because a
    download carries no Drive revision.
    """
    by_title: dict[str, list[Record]] = defaultdict(list)
    for e in inventory["entries"]:
        by_title[_title_of(e["path"])].append(e)
    lines = [_required_line(r, by_title) for r in required["exports"]]
    status = {line["id"]: line["status"] for line in lines}

    def topic(name: str) -> Record:
        ids = [r["id"] for r in required["exports"] if name in r["topics"]]
        found = sum(status[i] == _FOUND for i in ids)
        state = "no_title_known" if not ids else "found" if found == len(ids) else "partial" if found else "missing"
        return {"topic": name, "named": len(ids), "found": found, "status": state}

    claimed = {p for line in lines for p in line["paths"]}
    return {
        "schema": "dsi.required-exports-report.v1", "lines": lines, "topics": [topic(t) for t in required["topics"]],
        "other_files": sum(e["path"] not in claimed for e in inventory["entries"]), "complete": all(line["status"] == _FOUND for line in lines),
    }


def redacted_inventory(report: Record, change: Record) -> Record:
    """For the terminal and for a public issue: public titles and counts, no path and no digest."""
    return {
        "schema": report["schema"], "complete": report["complete"], "required": [{k: v for k, v in line.items() if k != "paths"} for line in report["lines"]],
        "topics": report["topics"], "other_files": report["other_files"], "files": change["counts"], "duplicate_groups": len(change["duplicates"]),
    }


def draft_manifest(
    inventory: Record, *, hmac_key: bytes, export_id: str, exported_at: str, exported_by: str, folder_snapshot: Record | None = None,
) -> Record:
    """A manifest in which every file is on hold and restricted. Importing it stores nothing that a search could find.

    A person then opens single files. The inventory cannot do that, because it only knows that a file can be read.
    """
    held = evaluation_contents((e["path"], e["sha256"], e["bytes"]) for e in inventory["entries"])
    origins = {} if folder_snapshot is None else _bind_inventory(inventory, folder_snapshot)
    members = [{
        "path": e["path"], "bytes": e["bytes"], "sha256": e["sha256"],
        "source_key": source_key(hmac_key, f"folder:{unicodedata.normalize('NFC', e['path'])}"), "revision": e["sha256"], "modified_at": None,
        "parent_key": None, "access_class": "restricted", "disposition": "hold", "source_state": "unclassified",
        **origins.get(e["path"], {}),
        **({"eval_holdout": True} if evaluation_path(e["path"]) or e["sha256"] in held else {}),
    } for e in inventory["entries"] if not unsafe_path(e["path"])]
    manifest = {"schema": MANIFEST_SCHEMA, "version": 1, "export_id": export_id, "exported_at": exported_at, "exported_by": exported_by, "members": members}
    check_manifest(stringify(manifest).encode())
    return {"manifest": manifest, "unsafe_paths": len(inventory["entries"]) - len(members)}


def _bind_inventory(inventory: Record, snapshot: Record) -> dict[str, Record]:
    """Bind the full local export to its checked folder enumeration by path, size, and exported bytes."""
    folders = {f["source_key"]: f["name"] for f in snapshot["files"] if f["kind"] == "folder"}
    by_path: dict[str, Record] = {}
    for f in snapshot["files"]:
        if f["kind"] != "file":
            continue
        parts = [folders[k] for k in f["lineage"][1:]] + [f["name"]]
        path = "/".join(parts)
        if any("/" in part for part in parts) or unsafe_path(path) or path in by_path:
            refuse("catalogue_export_path")
        by_path[path] = f
    files = {f["path"]: f for f in inventory["entries"]}
    if files.keys() != by_path.keys():
        refuse("catalogue_export_membership")
    origins = {}
    for path, e in files.items():
        f = by_path[path]
        if f["bytes"] != e["bytes"] or f["sha256"] != e["sha256"]:
            refuse("catalogue_export_bytes")
        revision = e["sha256"] if f["revision"] is None else digest({"source_key": f["source_key"], "revision": f["revision"]})
        origins[path] = {k: f[k] for k in ("source_key", "parent_key", "modified_at")} | {"revision": revision}
    return origins
