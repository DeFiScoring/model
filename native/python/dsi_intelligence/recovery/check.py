"""Compares a restored copy of the private stores with the watermarks that no backup holds. It reads only.

Without this, an old copy brings back what was withdrawn after the backup was made.
"""

from __future__ import annotations

import json
import os
from hashlib import file_digest
from pathlib import Path
from typing import Any

from ..core.canonical import loads, sha256
from ..core.errors import DsiError, fail, refuse
from ..core.journal import read_journal
from ..core.kit import has_exactly, is_digest
from ..intake.store import index_digest, read_index
from ..telemetry.kill_switch import read_switch
from ..telemetry.ledger import read_ledger

#: Folder in the state directory -> its watermark file. These are the places that the commands use.
JOURNALS = {
    "attempts": "attempts.json", "research/admissions": "admissions.json", "research/maintenance": "maintenance.json",
    "research/queue": "research-queue.json", "research/review": "intake-review.json", "verified": "verified.json",
}


def _journal(root: Path, marks: Path, folder: str, name: str) -> dict[str, Any] | None:
    file, mark = root / folder / "journal.jsonl", marks / name
    if not file.exists() and not mark.exists():
        return None
    events = read_journal(file, mark)[0]
    count = loads(mark.read_bytes())["count"] if mark.exists() else 0
    # A crash leaves one entry that the watermark does not know. More of them mean that the watermark is an old one itself.
    old_mark = len(events) > count + 1
    return {"state": "unproven" if old_mark else "current", "code": "watermark_older" if old_mark else None, "entries": len(events)}


def _object(root: Path, name: Any) -> bytes:
    if not is_digest(name):
        refuse("object_digest")
    try:
        data = (root / "objects" / name[:2] / name).read_bytes()
    except FileNotFoundError:
        refuse("object_missing")
    return data if sha256(data) == name else refuse("object_corrupt")


def _age(digest: str | None, mark: Path) -> tuple[str, str | None]:
    """A newer index can have held or withdrawn a passage, so only the newest one counts."""
    if not mark.exists():
        return "unproven", "no_watermark"
    seen = loads(mark.read_bytes())
    if not has_exactly(seen, ["index", "next"]) or not all(v is None or is_digest(v) for v in seen.values()):
        refuse("watermark_malformed")
    if digest == (seen["next"] or seen["index"]):
        return "current", None
    # An import stopped between its two marks. Either this is the newest index, or a copy from before that import.
    return ("unproven", "import_unfinished") if seen["next"] and digest == seen["index"] else refuse("index_not_the_newest")


def _research(root: Path, mark: Path) -> dict[str, Any] | None:
    """The index, its age and every file that it names."""
    if not (root / "index.json").exists():
        if (root / "objects").exists() and any(p.is_file() for p in (root / "objects").rglob("*")):
            refuse("index_missing")
        if not mark.exists():
            return None
        state, code = _age(None, mark)
        return {"state": state, "code": code, "entries": 0}
    state, code = _age(index_digest(root), mark)
    versions = [v for r in read_index(root)["records"].values() for v in r["versions"]]
    seen: set[str] = set()
    # The bytes of a source that was held, withheld or refused were never stored.
    for v in (v for v in versions if v["outcome"] == "candidate"):
        if v["object_digest"] not in seen:
            _object(root, v["object_digest"])
            seen.add(v["object_digest"])
        if v["documents_digest"] not in seen:
            seen.add(v["documents_digest"])
            for d in json.loads(_object(root, v["documents_digest"])):
                _object(root, d["text_digest"])
    return {"state": state, "code": code, "entries": len(versions)}


def _ledger_files(folder: Path) -> list[Path]:
    # The record of the last entry stays when the ledger itself is lost.
    if any(not head.with_suffix("").exists() for head in folder.glob("*.jsonl.head")):
        refuse("ledger_missing")
    return [f for f in sorted(folder.glob("*.jsonl")) if f.name != "journal.jsonl"]


def _ledger_digest(file: Path) -> str:
    head = file.with_name(f"{file.name}.head")
    journal = head.with_name(f"{head.name}-journal")
    if any(p.is_symlink() or not p.is_file() for p in (file, head)) or journal.is_symlink():
        refuse("ledger_unavailable")
    with file.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size:
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                refuse("ledger_incomplete")
            stream.seek(0)
        return file_digest(stream, "sha256").hexdigest()


def _ledgers(folder: Path, baseline: Path | None) -> dict[str, Any] | None:
    """Compare the complete stopped ledgers with a separately retained current set."""
    files = _ledger_files(folder)
    if baseline is not None:
        current = _ledger_files(baseline)
        if [f.name for f in files] != [f.name for f in current]:
            refuse("ledger_inventory_changed")
        for restored, kept in zip(files, current, strict=True):
            if _ledger_digest(restored) != _ledger_digest(kept):
                refuse("ledger_not_current")
            read_ledger(kept)
    if not files:
        return None
    entries = unsettled = 0
    for f in files:
        events = read_ledger(f)
        entries += len(events)
        settled = {e["reservation_id"] for e in events if e["kind"] == "settle"}
        unsettled += sum(e["kind"] == "reserve" and e["reservation_id"] not in settled for e in events)
    return {
        "state": "unproven" if baseline is None else "current", "code": "no_watermark" if baseline is None else None,
        "entries": entries, "unsettled": unsettled,
    }


def _switch(file: Path) -> dict[str, Any] | None:
    """A stop is safe at any age. An old permission is not: somebody can have stopped inference after the backup."""
    if not file.exists():
        return None
    if read_switch(file) == "enabled":
        refuse("inference_enabled")
    return {"state": "current", "code": None, "entries": None}


def _checked(check: Any, *args: Any) -> dict[str, Any] | None:
    try:
        return check(*args)
    except DsiError as e:
        return {"state": "refused", "code": e.code, "entries": None}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {"state": "refused", "code": "store_unreadable", "entries": None}


def check_restored(home: str | Path, watermarks: str | Path, *, metering_baseline: str | Path | None = None) -> dict[str, Any]:
    """One line for each store that the copy or the watermarks know. watermarks: the folder that was kept beside the backup."""
    root, marks = Path(os.path.realpath(home)), Path(os.path.realpath(watermarks))
    if not root.is_dir() or not marks.is_dir():
        fail("usage", "folder_missing", "the restored folder and the folder of the kept watermarks")
    found = {f: _checked(_journal, root, marks, f, name) for f, name in JOURNALS.items()}
    found["research"] = _checked(_research, root / "research", marks / "research-index.json")
    baseline = None if metering_baseline is None else Path(os.path.realpath(metering_baseline))
    if baseline is not None and (not baseline.is_dir() or baseline == root or root in baseline.parents or baseline in root.parents):
        found["attempts/ledgers"] = {"state": "refused", "code": "metering_baseline_not_separate", "entries": None}
    else:
        found["attempts/ledgers"] = _checked(_ledgers, root / "attempts", baseline)
    found["attempts/inference.switch"] = _checked(_switch, root / "attempts" / "inference.switch")
    stores = [{"store": f, **r} for f, r in sorted(found.items()) if r is not None]
    states = {s["state"] for s in stores}
    # Watermarks that came out of the copy itself agree with it at any age.
    own = root == marks or root in marks.parents
    state = "refused" if "refused" in states else "unproven" if own or "unproven" in states or not stores else "current"
    code = "watermarks_inside_copy" if own else None if stores else "nothing_found"
    return {"schema": "dsi.restore-check.v1", "state": state, "code": code, "stores": stores}
