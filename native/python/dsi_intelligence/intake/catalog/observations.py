"""Verify an offline pair of observations supplied by an authorized read-only folder exporter."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ...core.canonical import sha256
from ...core.errors import refuse
from ...core.kit import has_exactly
from ...core.times import is_utc, utc_ms
from ..jstext import parse_json
from .catalog import current_of, history_of, record_capture
from .snapshot import MAX_FOLDER_ITEMS, Record, _folder_metadata, _label, capture_folder, export_revision

EXPORT_SCHEMA = "dsi.drive-folder-export.v1"
MAX_EXPORT_BYTES = 16 * 1024 * 1024


class _Observations:
    """Adapts two complete offline listings to the same port used for live read-only capture."""

    def __init__(self, value: Record) -> None:
        self._root = value["root_id"]
        self._passes = (value["before"], value["after"])
        self._pass = -1
        self._visited: tuple[set[str], set[str]] = (set(), set())
        self._seen: set[str] = set()

    async def list_children(self, folder_id: str, token: str | None) -> Record:
        if folder_id == self._root:
            self._pass += 1
            self._seen = {self._root}
        observation = self._passes[self._pass].get(folder_id)
        if (
            token is not None or not has_exactly(observation, ("complete", "child_count", "items")) or observation["complete"] is not True
            or type(observation["child_count"]) is not int or not isinstance(observation["items"], list)
            or observation["child_count"] != len(observation["items"])
            or observation["child_count"] > MAX_FOLDER_ITEMS - len(self._seen) + 1
        ):
            refuse("partial_snapshot", "incomplete folder observation")
        for item in observation["items"]:
            if not isinstance(item, dict):
                refuse("partial_snapshot", "invalid folder item metadata")
            _folder_metadata(item)
            if item["id"] in self._seen:
                refuse("partial_snapshot", "a source has conflicting placements")
            self._seen.add(item["id"])
        self._visited[self._pass].add(folder_id)
        return {"items": observation["items"], "next": None}

    def check_coverage(self) -> None:
        if any(visited != set(observation) for visited, observation in zip(self._visited, self._passes, strict=True)):
            refuse("partial_snapshot", "folder observations outside the declared tree")


async def capture_export(value: Any, *, hmac_key: bytes, now: str) -> Record:
    if (
        not has_exactly(value, ("schema", "root_id", "captured_at", "before", "after")) or value["schema"] != EXPORT_SCHEMA
        or not _label(value["root_id"], 512) or not is_utc(value["captured_at"])
        or any(not isinstance(value[k], dict) or len(value[k]) > MAX_FOLDER_ITEMS + 1 for k in ("before", "after"))
    ):
        refuse("drive_export_malformed")
    if utc_ms(value["captured_at"]) > utc_ms(now) + 300_000:
        refuse("export_from_future")
    port = _Observations(value)
    captured = await capture_folder(
        port, value["root_id"], hmac_key=hmac_key, captured_at=value["captured_at"], classify=lambda _: "restricted",
    )
    port.check_coverage()
    return captured


def record_folder(catalog: Record, snapshot: Record) -> Record:
    """Append the complete observation, and return a summary without source keys or filenames."""
    root = snapshot["root_key"]
    prior = current_of(catalog, root)
    files = snapshot["files"]
    previous = {f["source_key"]: f for f in prior["snapshot"]["files"]} if prior is not None else {}
    if prior and snapshot["captured_at"] == prior["captured_at"] and snapshot["content_digest"] != prior["digest"]:
        refuse("capture_order_unknown")
    seen = {f["source_key"] for f in files}
    checks = {(f["source_key"], f["revision"]): f["sha256"] for f in files if f["revision"] and f["sha256"]}
    for event in history_of(catalog, root):
        for f in event["snapshot"]["files"]:
            now = checks.get((f["source_key"], f["revision"]))
            if now is not None and f["sha256"] is not None and f["sha256"] != now:
                refuse("revision_content_conflict")
    counts = Counter(
        "added" if f["source_key"] not in previous else "unchanged" if f == previous[f["source_key"]] else "changed" for f in files
    )
    counts["missing"] = len(previous.keys() - seen)
    empty = sha256(b"")
    same_bytes = Counter(f["sha256"] for f in files if f["kind"] == "file" and f["sha256"] not in (None, empty))
    recorded = record_capture(catalog, {
        "source_key": root, "revision": None, "digest": snapshot["content_digest"], "captured_at": snapshot["captured_at"], "snapshot": snapshot,
    })
    if recorded["status"] == "conflict":
        refuse(recorded["reason"])
    return {
        "schema": "dsi.drive-catalogue-summary.v1", "status": recorded["status"], "items": len(files), "changes": dict(counts),
        "duplicate_content_groups": sum(n > 1 for n in same_bytes.values()),
        "unversioned_files": sum(f["kind"] == "file" and not (f["revision"] or f["sha256"]) for f in files),
    }


class FolderStanding:
    """Bind reads to the current complete observation and retain withdrawals across reappearance."""

    def __init__(self, path: Path) -> None:
        self._current: dict[str, Record] = {}
        self._known: set[str] = set()
        self._retired: set[tuple[str, str | None]] = set()
        try:
            data = path.read_text("utf-8")
        except FileNotFoundError:
            return
        try:
            catalog = parse_json(data)
            observed: dict[str, set[str | None]] = defaultdict(set)
            for entry in catalog["log"]:
                if entry["type"] != "revision":
                    continue
                files = {f["source_key"]: f for f in entry["snapshot"]["files"] if f["kind"] == "file"}
                for key in observed.keys() - files.keys():
                    self._retired.update((key, version) for version in observed.pop(key))
                for key, file in files.items():
                    observed[key].add(export_revision(file))
                self._known.update(files)
                self._current = files
        except (ValueError, KeyError, TypeError):
            refuse("drive_catalogue_corrupt")

    def known(self, source: str) -> bool:
        return source in self._known

    def permits(self, version: Record, *, historical: bool = False) -> bool:
        source, revision = version["source_key"], version["revision"]
        if not self.known(source):
            return not version.get("catalogue_bound", False)
        file = self._current.get(source)
        if file is None or (source, revision) in self._retired:
            return False
        return historical or (
            revision == export_revision(file) and version["object_digest"] == file["sha256"] and version["parent_key"] == file["parent_key"]
        )
