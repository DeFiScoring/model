"""What an operator does between a download and an import: find exports, review files, open single ones, and see what changed.

Opening a file only allows this program to read it into the private store. It grants no use. Indexing, embedding, redistribution
and training each need a grant and an authenticated admission, see knowledge/release/prepare.py.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from ..core.canonical import digest, sha256, u16, u16len
from ..core.errors import DsiError, refuse
from ..core.kit import evaluation_path, has_exactly, is_digest, same_identity
from ..core.times import is_utc, utc_ms
from .importer import verify_bundle
from .jstext import stringify, trim
from .manifest import ACCESS, MANIFEST_SCHEMA, SOURCE_STATES, check_manifest
from .store import Store

Record = dict[str, Any]


def _tally(xs: Iterable[str]) -> dict[str, int]:
    n: dict[str, int] = {}
    for x in xs:
        n[x] = n.get(x, 0) + 1
    return n


def classify_exports(found: list[Record], index: Record) -> Record:
    """found: [{name, kind: "folder" | "file" | "special", files?: path -> bytes}] directly below the inbox.

    index: the index of the intake store. Every entry gets one status and the next step.
    """
    done = {s["snapshot_id"] for s in index["snapshots"]}
    stored = {v["object_digest"] for r in index["records"].values() for v in r["versions"]}
    entries = sorted((_classify(e, done, stored) for e in found), key=lambda e: u16(e["name"]))
    return {"schema": "dsi.export-discovery.v1", "counts": _tally(e["status"] for e in entries), "entries": entries}


def _classify(entry: Record, done: set[str], stored: set[str]) -> Record:
    name, kind = entry["name"], entry["kind"]
    if kind == "special":
        return {"name": name, "status": "refused", "code": "export_special_file"}
    if kind == "file":
        return {"name": name, "status": "loose_file", "next": "register or inventory" if name.lower().endswith(".xlsx") else "inventory"}
    files: dict[str, bytes] = entry["files"]
    if not files:
        return {"name": name, "status": "empty"}
    manifest = files.get("manifest.json")
    if manifest is None:
        # A plain download is recognised by its bytes, because its manifest stays in the private store.
        known = sum(sha256(b) in stored for b in files.values())
        if known == len(files):
            return {"name": name, "status": "imported", "files": known}
        return {"name": name, "status": "changed" if known else "download", "files": len(files), "next": "inventory"}
    snapshot_id = f"snp_{sha256(manifest)[:32]}"
    try:
        verify_bundle(manifest, {p: b for p, b in files.items() if p != "manifest.json"})
    except DsiError as e:
        return {"name": name, "status": "invalid", "code": e.code}
    if snapshot_id in done:
        return {"name": name, "status": "imported", "snapshot_id": snapshot_id}
    return {"name": name, "status": "ready", "snapshot_id": snapshot_id, "files": len(files) - 1, "next": "import"}


_ITEM = ("source_key", "sha256", "disposition", "access_class", "source_state", "reason")
_OPTIONAL = ("tabs", "attribution", "original_ids", "supersedes", "family", "eval_holdout")


def _bound(draft: Record) -> bool:
    return draft["export_id"].startswith("catalogue-")


def _matches(item: Record, member: Record, draft: Record) -> bool:
    return item["sha256"] == member["sha256"] and (
        (not _bound(draft) and "revision" not in item) or item.get("revision") == member["revision"]
    )


def _malformed(what: str) -> None:
    refuse("review_malformed", what)


def _filled(x: object) -> bool:
    return isinstance(x, str) and trim(x) != ""


def _valid_item(x: Record) -> bool:
    return (
        is_digest(x["sha256"]) and x["disposition"] in ("import", "hold") and x["access_class"] in ACCESS and x["source_state"] in SOURCE_STATES
        and _filled(x["reason"]) and u16len(x["reason"]) <= 500 and (x.get("eval_holdout") is None or isinstance(x["eval_holdout"], bool))
    )


def check_review(review: Any, draft: Record, log: list[Record] | None = None) -> Record:
    """A review names every file by its key and digest. It is stored as given, so that a later question finds who opened what and why.

    draft: the manifest from the last inventory, in which everything is on hold. log: earlier reviews.
    """
    if (
        not has_exactly(review, ("schema", "reviewer", "decided_at", "items")) or review["schema"] != "dsi.intake-review.v1"
        or not _filled(review["reviewer"]) or not is_utc(review["decided_at"]) or not isinstance(review["items"], list) or not review["items"]
    ):
        _malformed("fields")
    if same_identity(review["reviewer"], draft["exported_by"]):
        refuse("self_review", "the exporter cannot open a file")
    by_key = {m["source_key"]: m for m in draft["members"]}
    closed = _evaluation_members(draft, log or [], review["items"])
    seen: set[str] = set()
    for x in review["items"]:
        if not isinstance(x, dict) or any(k not in x for k in _ITEM) or any(k not in _ITEM + _OPTIONAL + ("revision",) for k in x):
            _malformed("item fields")
        if not _valid_item(x):
            _malformed("item")
        key = x["source_key"] if isinstance(x["source_key"], str) else None
        if key in seen:
            _malformed("one file is listed twice")
        m = by_key.get(key)
        if m is None:
            refuse("review_of_unknown_file")
        seen.add(key)
        if m["sha256"] != x["sha256"]:
            refuse("review_of_other_bytes", "the file changed after it was reviewed")
        if not _matches(x, m, draft):
            refuse("review_of_other_revision")
        if x["disposition"] == "import" and key in closed:
            refuse("evaluation_material", "a file of the evaluation stays closed")
    return review


def _evaluation_members(draft: Record, log: list[Record], proposed: Iterable[Any] = ()) -> set[str]:
    """Protect reviewed source identities and their nonempty bytes, including aliases in the current inventory."""
    reviews = [i for e in log for i in e["review"]["items"]]
    reviews.extend(proposed)
    marked = [
        i for i in reviews if isinstance(i, dict) and i.get("eval_holdout") is True
        and isinstance(i.get("source_key"), str) and is_digest(i.get("sha256"))
    ]
    closed = {i["source_key"] for i in marked}
    hashes = {i["sha256"] for i in marked}
    for m in draft["members"]:
        if m["source_key"] in closed or m.get("eval_holdout") is True or evaluation_path(m["path"]):
            closed.add(m["source_key"])
            if m["bytes"]:
                hashes.add(m["sha256"])
    return closed | {m["source_key"] for m in draft["members"] if m["bytes"] and m["sha256"] in hashes}


def _decisions(log: list[Record]) -> dict[str, Record]:
    """The last decision about each source, by the time of the decision. log: [{review, at}] in the order in which it was written."""
    last: dict[str, Record] = {}
    for e in sorted(log, key=lambda e: utc_ms(e["review"]["decided_at"])):
        review = e["review"]
        for item in review["items"]:
            last[item["source_key"]] = {**item, "reviewer": review["reviewer"], "decided_at": review["decided_at"], "logged_at": e["at"]}
    return last


def _own(d: Record, draft: Record) -> bool:
    """Someone who reviewed a file and later exported it has not reviewed that export independently."""
    return same_identity(d["reviewer"], draft["exported_by"])


def _status_of(m: Record, d: Record | None, draft: Record) -> str:
    if d is None or _own(d, draft):
        return "to_review"
    if not _matches(d, m, draft):
        return "changed_since_review"
    return "opened" if d["disposition"] == "import" else "kept_closed"


def review_queue(*, draft: Record, report: Record, change: Record, log: list[Record]) -> Record:
    """What a person still has to look at, most useful first. report and change come from the last inventory."""
    last, closed = _decisions(log), _evaluation_members(draft, log)
    needed = {p: line["id"] for line in report["lines"] for p in line["paths"]}
    status = {line["path"]: line["status"] for line in change["lines"]}
    same = {p: [x for x in group if x != p] for group in change["duplicates"] for p in group}
    items = []
    for m in draft["members"]:
        d = last.get(m["source_key"])
        protected = m["source_key"] in closed
        standing = _status_of(m, d, draft)
        items.append({
            "source_key": m["source_key"], "path": m["path"], "sha256": m["sha256"], "bytes": m["bytes"],
            "status": "kept_closed" if protected and standing == "opened" else standing,
            **({"revision": m["revision"]} if _bound(draft) else {}),
            "change": status.get(m["path"], "added"), "required_export": needed.get(m["path"]), "same_content_as": same.get(m["path"], []),
            **({"evaluation_material": True} if protected else {}),
            **({"last_review": {k: d[k] for k in ("reviewer", "decided_at", "disposition")}} if d else {}),
        })
    urgency = {"changed_since_review": 0, "to_review": 2}
    rank = lambda x: (8 if x.get("evaluation_material") else 0) + urgency.get(x["status"], 4) + (0 if x["required_export"] else 1)
    items.sort(key=lambda x: (rank(x), u16(x["path"])))
    return {
        "schema": "dsi.review-queue.v1", "inventory": digest(draft), "counts": _tally(i["status"] for i in items),
        "duplicate_groups": len(change["duplicates"]), "items": items,
    }


def review_template(queue: Record) -> Record:
    """A review file to fill in. It keeps everything closed until a person changes a line."""
    closed = {"disposition": "hold", "access_class": "restricted", "source_state": "unclassified", "reason": ""}
    return {"schema": "dsi.intake-review.v1", "reviewer": "", "decided_at": "", "items": [
        {"source_key": i["source_key"], "sha256": i["sha256"], **({"revision": i["revision"]} if "revision" in i else {}), **closed}
        for i in queue["items"] if i["status"] in ("to_review", "changed_since_review") and not i.get("evaluation_material")
    ]}


def approved_manifest(*, draft: Record, log: list[Record]) -> Record:
    """The manifest for the import. A file is open only when its last review opened these exact bytes.

    Everything else stays on hold, so a changed file closes itself. The date moves with the newest review, because the importer
    refuses to loosen a label for a second export of the same time.
    """
    last, closed = _decisions(log), _evaluation_members(draft, log)
    used: list[Record] = []

    def member(m: Record) -> Record:
        d = last.get(m["source_key"])
        if m["source_key"] in closed:
            return {**m, "disposition": "hold", "eval_holdout": True}
        if d is None or not _matches(d, m, draft) or _own(d, draft):
            return m
        used.append(d)
        labels = {k: d[k] for k in ("disposition", "access_class", "source_state")}
        return {**m, **labels, **{k: d[k] for k in _OPTIONAL if d.get(k) is not None}}

    members = [member(m) for m in draft["members"]]
    protected_bytes = {m["sha256"] for m in members if m["source_key"] in closed and m["bytes"]}
    # A decision that seals already imported bytes must be newer than the export it supersedes.
    sealed_at = [
        e["at"] for e in log if any(
            i.get("eval_holdout") is True and (i["source_key"] in closed or i["sha256"] in protected_bytes) for i in e["review"]["items"]
        )
    ]
    exported_at = max([draft["exported_at"], *(d["logged_at"] for d in used), *sealed_at], key=utc_ms)
    manifest = {
        "schema": MANIFEST_SCHEMA, "version": 1, "export_id": f"reviewed-{digest([draft, used])[:16]}", "exported_at": exported_at,
        "exported_by": draft["exported_by"], "members": members,
    }
    check_manifest(stringify(manifest).encode())
    return manifest


_BRIEF = ("version", "revision", "object_digest", "outcome", "reason", "access_class", "source_state", "snapshot_id", "imported_at")


def source_history(index: Record, candidate_id: str) -> list[Record]:
    """Every version of one source, oldest first, without its text."""
    r = index["records"].get(candidate_id)
    if r is None:
        refuse("unknown_candidate")
    before: list[Any] = [None, *r["versions"]]
    change = lambda old, v: "added" if old is None else "corrected" if v["object_digest"] != old["object_digest"] else "reclassified"
    return [{**{k: v[k] for k in _BRIEF}, "change": change(old, v)} for old, v in zip(before, r["versions"], strict=False)]


def store_status(store: Store) -> Record:
    """What the last import changed, and the state of the whole store.

    absent: sources that the newest export did not list. It does not remove them.
    """
    index = store.load_index()
    records, last = list(index["records"].values()), index["snapshots"][-1] if index["snapshots"] else None
    lines = store.read_snapshot(last["snapshot_id"])["lines"] if last else []
    listed, now = {line["candidate_id"] for line in lines}, [r["versions"][-1] for r in records]
    outcome_before = lambda r: r["versions"][-2]["outcome"] if len(r["versions"]) > 1 else None
    pick: Callable[[Callable[[Record], bool]], list[Record]] = lambda test: [r for r in records if test(r["versions"][-1])]
    changed = [
        {"candidate_id": r["candidate_id"], **source_history(index, r["candidate_id"])[-1], "before": outcome_before(r)}
        for r in pick(lambda v: last is not None and v["snapshot_id"] == last["snapshot_id"])
    ]
    detail = {
        "changed": changed,
        "refused": [{"candidate_id": line["candidate_id"], "reason": line["reason"]} for line in lines if line["outcome"] == "refused"],
        "absent": sorted(r["candidate_id"] for r in records if r["candidate_id"] not in listed) if last else [],
        "quarantined": [
            {"candidate_id": r["candidate_id"], "reason": r["versions"][-1]["reason"]}
            for r in pick(lambda v: v["outcome"] in ("corrupt", "refused", "unsupported"))
        ],
        "ambiguous_ids": [a for a in index["aliases"] if len(a["candidates"]) > 1],
    }
    summary = {
        "schema": "dsi.intake-status.v1", "imports": len(index["snapshots"]), "sources": len(records), "by_outcome": _tally(v["outcome"] for v in now),
        "reasons": _tally(v["reason"] for v in now if v["reason"]), "versions": sum(len(r["versions"]) for r in records),
        "corrected_sources": sum(len(r["versions"]) > 1 for r in records), "duplicate_content": sum(bool(v.get("same_content_as")) for v in now),
        "ambiguous_ids": len(detail["ambiguous_ids"]),
        "last_import": last and {
            "snapshot_id": last["snapshot_id"], "changes": _tally(c["change"] for c in changed), "refused": len(detail["refused"]),
            "absent": len(detail["absent"]),
        },
    }
    return {"summary": summary, "detail": detail}
