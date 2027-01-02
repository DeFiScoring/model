"""Verify an offline pair of observations supplied by an authorized read-only folder exporter."""

from __future__ import annotations

import os
import secrets
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ...core.canonical import digest, pretty, sha256
from ...core.errors import refuse
from ...core.journal import _sync_dir, write_private
from ...core.kit import has_exactly, is_digest
from ...core.state import private_dir, state_root
from ...core.times import is_utc, utc_ms
from ..jstext import parse_json
from .catalog import create_catalog, record_capture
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


def _revisions(catalog: Record) -> list[Record]:
    try:
        revisions = [e for e in catalog["log"] if e["type"] == "revision"]
        roots = {e["source_key"] for e in revisions}
    except (KeyError, TypeError):
        refuse("drive_catalogue_corrupt")
    if len(roots) > 1:
        refuse("catalogue_root_not_unique")
    return revisions


def record_folder(catalog: Record, snapshot: Record) -> Record:
    """Append changed observations and advance the time of the last complete check."""
    root, files = snapshot["root_key"], snapshot["files"]
    revisions = _revisions(catalog)
    prior = revisions[-1] if revisions else None
    if prior and prior["source_key"] != root:
        refuse("catalogue_root_not_unique")
    seen_at = catalog.get("observed_at", prior["captured_at"] if prior else None)
    at, last = utc_ms(snapshot["captured_at"]), utc_ms(seen_at)
    if at is None or (seen_at is not None and last is None):
        refuse("drive_catalogue_corrupt")
    changed = prior is None or snapshot["content_digest"] != prior["digest"]
    if changed and last is not None:
        if at < last:
            refuse("older_than_current")
        if at == last:
            refuse("capture_order_unknown")
    if changed:
        checks = {(f["source_key"], f["revision"]): f["sha256"] for f in files if f["revision"] and f["sha256"]}
        for event in revisions:
            for f in event["snapshot"]["files"]:
                now = checks.get((f["source_key"], f["revision"]))
                if now is not None and f["sha256"] is not None and f["sha256"] != now:
                    refuse("revision_content_conflict")
    previous = {f["source_key"]: f for f in prior["snapshot"]["files"]} if prior is not None else {}
    seen = {f["source_key"] for f in files}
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
    catalog["observed_at"] = snapshot["captured_at"] if last is None or at > last else seen_at
    return {
        "schema": "dsi.drive-catalogue-summary.v1", "status": recorded["status"], "items": len(files), "changes": dict(counts),
        "duplicate_content_groups": sum(n > 1 for n in same_bytes.values()),
        "unversioned_files": sum(f["kind"] == "file" and not (f["revision"] or f["sha256"]) for f in files),
    }


def _read_optional(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        refuse("drive_catalogue_unreadable")


def _save(path: Path, data: bytes) -> None:
    private_dir(path.parent)
    staged = path.with_name(f".drive-{secrets.token_hex(8)}.tmp")
    try:
        write_private(staged, data)
        os.replace(staged, path)
        _sync_dir(path.parent)
    finally:
        staged.unlink(missing_ok=True)


class FolderCatalogue:
    """The current catalogue and its independently retained digest. Updates run under the intake writer lock."""

    def __init__(self, path: Path) -> None:
        self._file = path
        store = path.parent
        mark = store.parent / "watermarks" / f"{store.name}-drive-catalogue.sha256"
        self._watermark = state_root({"DSI_HOME": str(mark)})
        if self._watermark.is_relative_to(store):
            refuse("watermark_inside_store")

    def _read(self) -> tuple[Record, str | None, str | None]:
        data = _read_optional(self._file)
        mark = _read_optional(self._watermark)
        try:
            catalog = create_catalog() if data is None else parse_json(data.decode("utf-8"))
            expected = mark.decode("ascii").removesuffix("\n") if mark is not None else None
            if (not isinstance(catalog, dict) or catalog.get("schema") != "dsi.drive-catalog.v1" or catalog.get("version") != 1
                    or not isinstance(catalog.get("log"), list)):
                refuse("drive_catalogue_corrupt")
            if expected is not None and not is_digest(expected):
                refuse("drive_catalogue_watermark_corrupt")
            if expected is None and "observed_at" in catalog:
                refuse("drive_catalogue_watermark_missing")
        except ValueError:
            refuse("drive_catalogue_corrupt")
        return catalog, sha256(data) if data is not None else None, expected

    def snapshot(self) -> Record:
        revisions = _revisions(self.read())
        if not revisions:
            refuse("catalogue_root_not_unique")
        return revisions[-1]["snapshot"]

    def read(self) -> Record:
        catalog, actual, expected = self._read()
        if expected is not None and actual != expected:
            refuse("drive_catalogue_behind_watermark")
        return catalog

    def record(self, snapshot: Record) -> Record:
        catalog, actual, expected = self._read()
        report = record_folder(catalog, snapshot)
        data = pretty(catalog).encode()
        next_digest = sha256(data)
        # Mark first. An interruption may withhold reads. Only replaying the exact marked transition can finish it.
        if expected is not None and actual != expected and next_digest != expected:
            refuse("drive_catalogue_behind_watermark")
        if next_digest != expected:
            _save(self._watermark, f"{next_digest}\n".encode("ascii"))
        if next_digest != actual:
            _save(self._file, data)
        return report


class FolderStanding:
    """Bind reads to the current complete observation and retain withdrawals across reappearance."""

    def __init__(self, path: Path) -> None:
        self._current: dict[str, Record] = {}
        self._known: set[str] = set()
        self._retired: set[tuple[str, str | None]] = set()
        try:
            catalog = FolderCatalogue(path).read()
            observed: dict[str, set[str | None]] = defaultdict(set)
            for entry in _revisions(catalog):
                files = {f["source_key"]: f for f in entry["snapshot"]["files"] if f["kind"] == "file"}
                for key in observed.keys() - files.keys():
                    self._retired.update((key, version) for version in observed.pop(key))
                for key, file in files.items():
                    observed[key].add(export_revision(file))
                self._known.update(files)
                self._current = files
        except (ValueError, KeyError, TypeError):
            refuse("drive_catalogue_corrupt")

    def known(self, source: str | None) -> bool:
        return source is not None and source in self._known

    def scope_of(self, source: str | None) -> str | None:
        """Exact bytes, ancestry and revision of a currently open catalogue source."""
        if source is None:
            return None
        file = self._current.get(source)
        if file is None or file["sha256"] is None or (source, export_revision(file)) in self._retired:
            return None
        return digest(file)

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
