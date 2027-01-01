"""Offline intake commands. Private output goes only to the research store. The terminal gets counts and reason codes."""

from __future__ import annotations

import json
import os
import secrets
import stat
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, BinaryIO

from ..core.canonical import canonical, pretty, sha256
from ..core.errors import EXIT, DsiError, fail, refuse
from ..core.journal import Journal, write_private
from ..core.options import OptionError, parse
from ..core.state import private_dir, state_root, store_dir
from ..core.strict import parse as parse_strict
from ..core.times import iso, utc_ms
from .catalog.catalog import create_catalog, current_of, record_capture
from .catalog.inventory import check_required, compare_inventories, draft_manifest, redacted_inventory, take_inventory
from .catalog.observations import MAX_EXPORT_BYTES, capture_export, record_folder
from .catalog.reconcile import accepted_by, apply_overlay, reconcile_tabs, redacted_summary
from .catalog.snapshot import capture_workbook, source_key, xlsx_port
from .importer import MAX_BUNDLE_BYTES, import_export
from .jstext import decode_utf8, parse_json, trim
from .operator import approved_manifest, check_review, classify_exports, review_queue, review_template, source_history, store_status
from .restricted import parse_restricted
from .store import Store, open_store
from .zip import ZIP_LIMITS

NAME = "intake"
SUMMARY = (
    "Offline research intake: intake discover [DIR] | intake catalog FILE.json | intake register FILE.xlsx"
    " | intake inventory DIR --exported-by NAME [--bind-catalog] | intake review"
    " | intake decide REVIEW.json | intake import DIR [--approved | --manifest FILE] | intake status | intake history CANDIDATE"
)
_CATALOG = Path(__file__).parent / "catalog"
Record = dict[str, Any]


def _public(name: str) -> Record:
    return json.loads((_CATALOG / name).read_text("utf-8"))


def _regular_bytes(f: BinaryIO, limit: int) -> bytes:
    before = os.fstat(f.fileno())
    if not stat.S_ISREG(before.st_mode):
        refuse("export_special_file")
    if before.st_size > limit:
        refuse("bundle_too_large")
    data = f.read(before.st_size + 1)
    after = os.fstat(f.fileno())
    if len(data) != before.st_size or (before.st_mtime_ns, before.st_ctime_ns) != (after.st_mtime_ns, after.st_ctime_ns):
        refuse("export_changed_during_read")
    return data


def _read(file: str | Path, *, limit: int = ZIP_LIMITS["max_archive_bytes"]) -> bytes:
    try:
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
            return _regular_bytes(f, limit)
    except (OSError, ValueError):
        fail("usage", "input_unreadable")


def _read_json(file: str) -> Any:
    data = _read(file)
    try:
        return parse_json(decode_utf8(data))
    except ValueError:
        fail("usage", "input_unreadable")


def _read_export(
    base: Path, *, all: bool = False, max_member_bytes: int = ZIP_LIMITS["max_archive_bytes"], max_total_bytes: int = MAX_BUNDLE_BYTES,
) -> dict[str, bytes]:
    """Every file below a directory. In an export, manifest.json is the manifest and no member. A link is refused."""
    files, total = {}, 0
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def walk(name: str | Path, parent: int | None, prefix: str, depth: int) -> None:
        nonlocal total
        if depth > 32:
            refuse("export_depth_limit")
        fd = os.open(name, directory, dir_fd=parent)
        try:
            with os.scandir(fd) as entries:
                for e in entries:
                    rel = prefix + e.name
                    if not _is_text(rel):
                        fail("usage", "input_unreadable")
                    if e.is_dir(follow_symlinks=False):
                        walk(e.name, fd, f"{rel}/", depth + 1)
                    elif not e.is_file(follow_symlinks=False):
                        refuse("export_special_file")
                    elif all or rel != "manifest.json":
                        if len(files) >= ZIP_LIMITS["max_members"]:
                            refuse("bundle_too_large")
                        with os.fdopen(os.open(e.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd), "rb") as f:
                            data = _regular_bytes(f, min(max_member_bytes, max_total_bytes - total))
                        files[rel] = data
                        total += len(data)
        finally:
            os.close(fd)

    try:
        walk(base, None, "", 0)
    except OSError:
        fail("usage", "input_unreadable")
    return files


def _is_text(name: str) -> bool:
    """A file name that is not UTF-8 has no exact form in a manifest."""
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


class _PrivateFiles:
    """Private JSON files in the research store, and the key that hides which source an ID stands for."""

    def __init__(self, root: Path) -> None:
        self._root, key = root, root / "source-key.bin"
        if not key.exists():
            write_private(key, secrets.token_bytes(32))
        self.hmac_key = _read(key)

    def json(self, name: str) -> Any:
        file = self._root / name
        return parse_json(file.read_text("utf-8")) if file.exists() else None

    def save(self, name: str, value: Any) -> None:
        staged = self._root / f".intake-{secrets.token_hex(12)}.tmp"
        try:
            with os.fdopen(os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(pretty(value).encode())
                f.flush()
                os.fsync(f.fileno())
            os.replace(staged, self._root / name)
        finally:
            staged.unlink(missing_ok=True)


def _catalogue_snapshot(files: _PrivateFiles) -> Record:
    catalog = files.json("drive-folder-catalog.json") or create_catalog()
    roots = {e["source_key"] for e in catalog["log"] if e["type"] == "revision"}
    if len(roots) != 1:
        refuse("catalogue_root_not_unique")
    return current_of(catalog, next(iter(roots)))["snapshot"]


def _inventory(root: Path, folder: str, now: str, exported_by: str, *, bind_catalog: bool = False) -> tuple[Record, bool]:
    """Lists a downloaded folder. The paths and the draft manifest stay in the research store."""
    files = _PrivateFiles(root)
    found = take_inventory(_read_export(Path(os.path.abspath(folder)), all=True), captured_at=now)
    change = compare_inventories(files.json("folder-inventory.json"), found)
    report = check_required(_public("required-exports.v1.json"), found)
    if not found["entries"]:
        fail("usage", "export_empty")
    snapshot = _catalogue_snapshot(files) if bind_catalog else None
    export_id = f"folder-{found['digest'][:16]}" if snapshot is None else f"catalogue-{snapshot['content_digest'][:16]}"
    draft = draft_manifest(found, hmac_key=files.hmac_key, export_id=export_id, exported_at=now, exported_by=exported_by, folder_snapshot=snapshot)
    files.save("folder-inventory.json", found)
    files.save("folder-report.json", {"report": report, "change": change})
    files.save("draft-manifest.json", draft["manifest"])
    unsafe = draft["unsafe_paths"]
    shown = {
        **redacted_inventory(report, change), "unsafe_paths": unsafe, "held_until_reviewed": len(draft["manifest"]["members"]),
        **({"catalogue_bound": True} if bind_catalog else {}),
    }
    return shown, report["complete"] and not unsafe


async def _register(store: Store, file: str, now: str) -> tuple[Record, bool]:
    files = store.with_lock(lambda: _PrivateFiles(store.root))
    data = _read(file)
    parsed = parse_restricted(name="register.xlsx", bytes=data)
    if not parsed["ok"]:
        refuse(parsed["code"])
    port = xlsx_port(tabs=parsed["result"]["tabs"], digest=sha256(data), modified_at=None)
    capture = await capture_workbook(port, source_key=source_key(files.hmac_key, "master-register"), captured_at=now, access_class="restricted")
    return store.with_lock(lambda: _record_register(files, capture["snapshot"]))


def _record_register(files: _PrivateFiles, snapshot: Record) -> tuple[Record, bool]:
    policy, overlay = _public("tab-policy.v1.json"), files.json("tab-overlay.json")
    reviewed = apply_overlay(policy, overlay)
    # Only a snapshot that a reviewer accepted becomes the baseline of later comparisons.
    accepted = accepted_by(overlay, snapshot)
    previous = snapshot if accepted else files.json("register-baseline.json")
    reconciliation = reconcile_tabs(policy=reviewed, observed=snapshot["tabs"], previous=previous and previous["tabs"])
    catalog = files.json("research-catalog.json") or create_catalog()
    recorded = record_capture(catalog, {
        "source_key": snapshot["source_key"], "name": "master-register", "revision": snapshot["revision"], "digest": snapshot["content_digest"],
        "modified_at": snapshot["modified_at"], "captured_at": snapshot["captured_at"], "parent_key": None, "access_class": snapshot["access_class"],
    })
    if recorded["status"] == "conflict":
        refuse(recorded["reason"])
    files.save("research-catalog.json", catalog)
    files.save("register-reconciliation.json", {"snapshot": snapshot, "reconciliation": reconciliation})
    if accepted:
        files.save("register-baseline.json", snapshot)
    # Without an accepted baseline a changed header or formula cannot be seen, so the result is not complete.
    ok = (
        previous is not None and reconciliation["no_silent_omissions"] and reconciliation["baseline_reconciles"]
        and reconciliation["totals"]["review_required"] == 0
    )
    return {
        **redacted_summary(reconciliation, policy, snapshot), "content_digest": snapshot["content_digest"], "accepted_baseline": previous is not None,
        "catalog": recorded["status"],
    }, ok


def _discover(root: Path, folder: str | None, index: Record) -> Record:
    """Folders and files directly below the inbox. Nothing is followed out of it."""
    base = root / "inbox" if folder is None else Path(os.path.abspath(folder))
    if folder is None:
        private_dir(base)
    try:
        with os.scandir(base) as found:
            entries = list(found)
    except OSError:
        fail("usage", "input_unreadable")

    def look(e: os.DirEntry[str]) -> Record:
        if not _is_text(e.name):
            fail("usage", "input_unreadable")
        if e.is_file(follow_symlinks=False):
            return {"name": e.name, "kind": "file"}
        if not e.is_dir(follow_symlinks=False):
            return {"name": e.name, "kind": "special"}
        try:
            return {"name": e.name, "kind": "folder", "files": _read_export(base / e.name, all=True)}
        except DsiError as x:
            if x.code != "export_special_file":
                raise
            return {"name": e.name, "kind": "special"}

    return classify_exports([look(e) for e in entries], index)


def _inventoried(files: _PrivateFiles) -> Record:
    """The last inventory with its draft manifest. A review without one has nothing to refer to."""
    draft, last = files.json("draft-manifest.json"), files.json("folder-report.json")
    if not draft or not last:
        fail("usage", "no_inventory", "run intake inventory first")
    return {"draft": draft, **last}


def _refresh(files: _PrivateFiles, log: Journal) -> Record:
    """Rebuilds the private queue, the template and the manifest from the inventory and every review."""
    known, entries = _inventoried(files), log.entries()
    queue, manifest = review_queue(**known, log=entries), approved_manifest(draft=known["draft"], log=entries)
    made = {"review-queue.json": queue, "review-template.json": review_template(queue), "approved-manifest.json": manifest}
    for name, value in made.items():
        files.save(name, value)
    return {
        "schema": queue["schema"], "counts": queue["counts"], "duplicate_groups": queue["duplicate_groups"],
        "open_for_import": sum(m["disposition"] == "import" for m in manifest["members"]), "private_files": list(made),
    }


def _decide(files: _PrivateFiles, log: Journal, file: str, now: str) -> Record:
    given = _read_json(file)
    draft = _inventoried(files)["draft"]
    review = check_review(given, draft, log.entries())
    if utc_ms(review["decided_at"]) > utc_ms(now) + 300_000:
        refuse("review_from_future")
    # A review that makes no valid manifest is refused before it is written down.
    event = {"review": review, "at": now}
    approved_manifest(draft=draft, log=[*log.entries(), event])
    text = canonical(review)
    added = log.append(event, lambda entries: all(canonical(e["review"]) != text for e in entries))
    return {"review": "already_recorded" if added is None else "recorded", **_refresh(files, log)}


#: action -> [takes an input: "yes", "no" or "optional", options that it accepts]
_LEGACY_ACTIONS: dict[str, list[str]] = {
    "discover": ["optional"], "register": ["yes"], "inventory": ["yes", "exported-by", "bind-catalog"], "review": ["no"], "decide": ["yes"],
    "import": ["yes", "manifest", "approved"], "status": ["no"], "history": ["yes"],
}
_ACTIONS = {**_LEGACY_ACTIONS, "catalog": ["yes"]}


def _arguments(argv: Sequence[str]) -> tuple[str, str | None, dict[str, Any]]:
    try:
        values, words = parse(argv, {"exported-by": "text", "manifest": "text", "approved": "flag", "bind-catalog": "flag"}, positionals=True)
    except OptionError:
        fail("usage", "invalid_arguments")
    action, given = words[0] if words else "", words[1] if len(words) > 1 else None
    if action not in _ACTIONS:
        # This first-line diagnostic is part of the legacy CLI parity contract. Help lists native additions.
        fail("usage", "unknown_action", ", ".join(_LEGACY_ACTIONS))
    needs, *allowed = _ACTIONS[action]
    if (
        len(words) > 2 or (needs == "yes" and not given) or (needs == "no" and given is not None) or any(k not in allowed for k in values)
        or (action == "inventory" and not trim(values.get("exported-by", ""))) or ("manifest" in values and "approved" in values)
    ):
        fail("usage", "invalid_arguments", SUMMARY)
    return action, given, values


async def run(argv: Sequence[str], io: Any) -> int:
    action, given, values = _arguments(argv)
    now, env = iso(time.time() * 1000), getattr(io, "env", None)
    env = os.environ if env is None else env
    marks = state_root(env) / "watermarks"
    store = open_store(store_dir("research", env), watermark=marks / "research-index.json")
    root = store.root
    log = lambda: Journal(dir=root / "review", watermark=marks / "intake-review.json")

    def say(report: Record, ok: bool = True) -> int:
        io.out(pretty(report))
        return EXIT["ok"] if ok else EXIT["failed"]

    if action == "discover":
        d = _discover(root, given, store.load_index())
        _PrivateFiles(root).save("discovery.json", d)
        problems = sorted(e["code"] for e in d["entries"] if "code" in e)
        report = {"schema": d["schema"], "counts": d["counts"], "problems": problems, "private_files": ["discovery.json"]}
        return say(report, not d["counts"].get("invalid") and not d["counts"].get("refused"))
    if action == "catalog":
        try:
            observations = parse_strict(_read(given, limit=MAX_EXPORT_BYTES))
        except DsiError:
            refuse("drive_export_malformed")
        files = store.with_lock(lambda: _PrivateFiles(root))
        snapshot = await capture_export(observations, hmac_key=files.hmac_key, now=now)

        def append() -> Record:
            catalog = files.json("drive-folder-catalog.json") or create_catalog()
            report = record_folder(catalog, snapshot)
            if report["status"] != "duplicate":
                files.save("drive-folder-catalog.json", catalog)
            return report

        return say(store.with_lock(append))
    if action == "register":
        return say(*await _register(store, given, now))
    if action == "inventory":
        return say(*store.with_lock(lambda: _inventory(root, given, now, values["exported-by"], bind_catalog=bool(values.get("bind-catalog")))))
    if action == "review":
        return say(store.with_lock(lambda: _refresh(_PrivateFiles(root), log())))
    if action == "decide":
        return say(store.with_lock(lambda: _decide(_PrivateFiles(root), log(), given, now)))
    if action == "status":
        status, files = store_status(store), _PrivateFiles(root)
        files.save("intake-status.json", status["detail"])
        queue = files.json("review-queue.json")
        return say({**status["summary"], "review_queue": queue["counts"] if queue else None, "private_files": ["intake-status.json"]})
    if action == "history":
        return say({"schema": "dsi.source-history.v1", "candidate_id": given, "versions": source_history(store.load_index(), given)})
    # The log decides, and not a file that was written before the last review.
    if values.get("approved"):
        store.with_lock(lambda: _refresh(_PrivateFiles(root), log()))
    base = Path(os.path.abspath(given))
    own = base / "manifest.json"
    file = root / "approved-manifest.json" if values.get("approved") else Path(os.path.abspath(values.get("manifest", own)))
    data = _read(file)

    def check_review_current() -> None:
        private = _PrivateFiles(root)
        draft = _inventoried(private)["draft"]
        if draft["export_id"].startswith("catalogue-"):
            accepted = _catalogue_snapshot(private)["content_digest"][:16]
            if draft["export_id"] != f"catalogue-{accepted}":
                refuse("catalogue_changed_since_inventory")
        if canonical(approved_manifest(draft=draft, log=log().entries())) != canonical(parse_json(decode_utf8(data))):
            refuse("intake_review_changed")

    return say(import_export(
        store=store, manifest_bytes=data, files=_read_export(base, all=file != own), imported_at=now,
        preflight=check_review_current if values.get("approved") else None,
    ))
