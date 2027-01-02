"""Offline import: a verified export goes in, immutable candidate records come out.

    manifest and every byte checked -> each member parsed in the restricted process -> aliases reconciled -> one atomic commit

A member that is withheld, held, unsupported or corrupt is counted, and its original is never written where a reader can reach
it. A fault of the whole bundle (missing, extra or altered member, bad manifest) imports nothing.
"""

from __future__ import annotations

import json
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..core.canonical import canonical, sha256, u16, utf8
from ..core.contracts import assert_contract
from ..core.errors import refuse
from ..core.jsre import js
from ..core.kit import NORMALIZATION_VERSION, evaluation_path, normalize_text, secret_kind, short_id
from ..core.times import utc_ms
from .catalog.observations import FolderStanding
from .jstext import narrow, stringify, trim, truthy, wide
from .manifest import check_manifest, source_state
from .parsers.index import PARSER_VERSION
from .restricted import parse_restricted
from .store import Store
from .zip import ZIP_LIMITS

OUTCOMES = ("candidate", "withheld", "held", "unsupported", "corrupt", "refused")
MAX_BUNDLE_BYTES = 512 * 1024 * 1024
_UNSUPPORTED = frozenset(["unsupported_type", "isolated_parser_required", "archive_unsupported"])
_REFUSED = frozenset([
    "archive_unsafe_path", "archive_special_file", "archive_expansion_ratio", "archive_expansion_total", "archive_member_too_large",
    "archive_too_many_members", "archive_encrypted", "archive_duplicate_name", "archive_overlapping_members", "xml_doctype_refused",
    "xml_entity_refused", "ooxml_active_content", "secret_like_value", "text_over_limits", "archive_nested_over_limits", "parser_timeout",
])
Record = dict[str, Any]
Parse = Callable[..., Record]


def _outcome_of(code: str) -> str:
    return "unsupported" if code in _UNSUPPORTED else "refused" if code in _REFUSED else "corrupt"


_POLICY = json.loads((Path(__file__).parent / "catalog" / "tab-policy.v1.json").read_text("utf-8"))
_BLANKS = js(r"\s+")


def _plain_title(s: str) -> str:
    return _BLANKS.sub(" ", trim(unicodedata.normalize("NFKC", s))).lower()


def _column(s: str) -> str:
    return trim(normalize_text(s))


_PUBLIC_HOLD = frozenset(_plain_title(t) for t, d in _POLICY["tabs"].items() if d["disposition"] != "import")


def _held_tab(tab: Record, d: Record | None) -> str | None:
    """Why a tab is held although its disposition says import, or None. The public policy and a hidden tab both need more than the export."""
    if d is None or d["disposition"] != "import":
        return "disposition"
    if _plain_title(tab["title"]) in _PUBLIC_HOLD:
        return "public_policy"
    return "hidden_tab" if tab["hidden"] and d.get("hidden_reviewed") is not True else None


def verify_bundle(
    manifest_bytes: bytes, files: Mapping[str, bytes], *, max_member_bytes: int = ZIP_LIMITS["max_archive_bytes"], max_total_bytes: int = MAX_BUNDLE_BYTES,
) -> Record:
    """The checked manifest. files: path -> bytes, with exactly the members that the manifest lists."""
    manifest = check_manifest(manifest_bytes)
    total = 0
    for m in manifest["members"]:
        data = files.get(m["path"])
        if data is None:
            refuse("member_missing")
        if len(data) != m["bytes"]:
            refuse("member_size_mismatch")
        total += len(data)
        if len(data) > max_member_bytes or total > max_total_bytes:
            refuse("bundle_too_large")
        if sha256(data) != m["sha256"]:
            refuse("member_digest_mismatch")
    if len(files) != len(manifest["members"]):
        refuse("member_unlisted")
    return manifest


def _tab_of(segment: Record) -> str | None:
    return segment.get("range", {}).get("tab")


def _keep(doc: Record, test: Callable[[Record], bool]) -> Record:
    """The document with only the kept ranges. The text is rebuilt, so nothing that was held stays in it."""
    segments = [s for s in doc["segments"] if test(s)]
    if len(segments) == len(doc["segments"]):
        return doc
    source, parts, moved, at = wide(doc["text"]), [], [], 0
    for s in segments:
        if at and s.get("part", 1) == 1:
            parts.append("\n")
            at += 1
        parts.append(source[s["start"] : s["end"]])
        moved.append({**s, "start": at, "end": at + s["end"] - s["start"]})
        at = moved[-1]["end"]
    return {**doc, "text": narrow("".join(parts)), "segments": moved}


def _sort_tabs(m: Record, found: list[Record]) -> tuple[set[str], Record] | str:
    """(titles that are open, counts by disposition), or a reason to stop. Every tab needs a reviewed disposition. One without is held."""
    described: Record = m.get("tabs") or {}
    allowed: set[str] = set()
    counts = {"import": 0, "hold": 0, "out-of-scope": 0}
    titles: set[str] = set()
    for t in found:
        d = described.get(t.get("title"))
        title = _plain_title(t["title"])
        if title in titles:
            return "tab_schema_mismatch"
        titles.add(title)
        head = [_column(c["v"]) for c in t["rows"][0]["cells"]] if t["rows"] else []
        if d is not None:
            header = d.get("header")
            if header is not None and (not isinstance(header, list) or not all(isinstance(h, str) for h in header)):
                return "tab_schema_mismatch"
            if any(d.get(k) is not None and not isinstance(d[k], str) for k in ("id_column", "state_column")):
                return "tab_schema_mismatch"
            if header and [_column(h) for h in header] != head:
                return "tab_schema_mismatch"
            if d["disposition"] == "import" and any(truthy(d.get(k)) and head.count(_column(d[k])) != 1 for k in ("id_column", "state_column")):
                return "tab_schema_mismatch"
        if _held_tab(t, d):
            counts["out-of-scope" if d is not None and d["disposition"] == "out-of-scope" else "hold"] += 1
        else:
            counts["import"] += 1
            allowed.add(t["title"])
    if set(described) - {t.get("title") for t in found}:
        return "tab_missing"
    return allowed, counts


def _column_value(m: Record, segment: Record, field: str) -> str | None:
    row = segment.get("row")
    spec = (m.get("tabs") or {}).get(_tab_of(segment)) if row is not None else None
    column = (spec or {}).get(field)
    return row.get(_column(column), "") if truthy(column) else None


def _parse_member_record(m: Record, data: bytes, parse: Parse, isolated_pdf: Parse | None) -> Record:
    if m["access_class"] == "withheld":
        return {"outcome": "withheld", "reason": "access_class_withheld"}
    if m["disposition"] == "hold":
        return {"outcome": "held", "reason": "disposition_hold"}
    r = parse(name=m["path"], bytes=data)
    if not r["ok"] and r["code"] == "isolated_parser_required" and isolated_pdf:
        r = isolated_pdf(name=m["path"], bytes=data)
    if not r["ok"]:
        return {"outcome": _outcome_of(r["code"]), "reason": r["code"]}
    result, tabs = r["result"], {"import": 0, "hold": 0, "out-of-scope": 0}
    documents = result["documents"]
    # A CSV is one table. Its member disposition is enough, unless the manifest also describes the table.
    if "tabs" in result and (result["media"] != "csv" or "tabs" in m):
        sorted_tabs = _sort_tabs(m, result["tabs"])
        if isinstance(sorted_tabs, str):
            return {"outcome": "corrupt", "reason": sorted_tabs}
        allowed, tabs = sorted_tabs
        documents = [_keep(d, lambda s: _tab_of(s) in allowed) for d in documents]
        if not any(d["segments"] for d in documents):
            return {"outcome": "held", "reason": "no_tab_approved", "tabs": tabs}
    if any(secret_kind(d["text"]) for d in documents):
        return {"outcome": "refused", "reason": "secret_like_value"}
    documents, duplicate_ids, invalid_ids = _identified(m, documents)
    if not documents:
        return {"outcome": "corrupt", "reason": "invalid_original_ids" if invalid_ids else "conflicting_original_ids"}
    return {
        "outcome": "candidate", "reason": None, "media": result["media"], "notes": result["notes"], "documents": documents, "duplicate_ids": duplicate_ids,
        **({"invalid_ids": invalid_ids} if invalid_ids else {}),
        **({"tabs": tabs} if result["media"] == "xlsx" else {}),
    }


def _identified(m: Record, documents: list[Record]) -> tuple[list[Record], int, int]:
    """Gives each segment its original ID and source state. Two rows with one ID: neither is taken over the other."""
    id_of = lambda s: _column_value(m, s, "id_column")
    seen = Counter((_tab_of(s), id_of(s)) for d in documents for s in d["segments"] if s.get("part", 1) == 1)
    rejected: set[int] = set()
    duplicates = invalid = 0
    out = []
    for d in documents:
        rejected.clear()
        for s in d["segments"]:
            original = id_of(s)
            if original is None:
                continue
            if not original or original != trim(original):
                invalid += 1
            elif seen[_tab_of(s), original] > 1:
                duplicates += 1
            else:
                continue
            rejected.add(s["start"])
        kept = _keep(d, lambda s: s["start"] not in rejected)
        if kept["segments"]:
            out.append({"member": d["member"], "object_digest": d["sha256"], "text": kept["text"], "segments": [_labelled(m, s) for s in kept["segments"]]})
    return out, duplicates, invalid


def _labelled(m: Record, segment: Record) -> Record:
    original, value = _column_value(m, segment, "id_column"), _column_value(m, segment, "state_column")
    state = m["source_state"] if value is None else source_state(value)
    return {**{k: v for k, v in segment.items() if k != "row"}, "original_ids": [original] if original else [], "source_state": state}


_ACCESS_ORDER = ("public", "programme-internal", "restricted", "withheld")
_STATE_ORDER = ("verified", "proposed", "unclassified", "superseded", "rejected")
_SKEW_MS = 300_000


def _shut(m: Record) -> bool:
    """Withheld or held: no text is read, so this always wins over an earlier label."""
    return m["access_class"] == "withheld" or m["disposition"] == "hold"


def _open_tabs(m: Record) -> list[str]:
    tabs = m.get("tabs") or {}
    return [f"{t}\0{'true' if tabs[t].get('hidden_reviewed') is True else 'false'}" for t in tabs if tabs[t]["disposition"] == "import"]


def _looser(last: Record, m: Record, eval_holdout: bool) -> bool:
    """Two exports with the same time contradict each other. Then only the stricter labels count."""
    return (
        _ACCESS_ORDER.index(m["access_class"]) < _ACCESS_ORDER.index(last["access_class"])
        or _STATE_ORDER.index(m["source_state"]) < _STATE_ORDER.index(last["source_state"])
        or (last["outcome"] == "held" and m["disposition"] != "hold")
        or (last.get("eval_holdout") is True and not eval_holdout)
        or (last["outcome"] == "candidate" and "open_tabs" in last and any(t not in last["open_tabs"] for t in _open_tabs(m)))
    )


def member_key(source_key: str, member: str | None) -> str:
    """An archive member is a source of its own, below the archive it came from."""
    return source_key if member is None else f"src_{sha256(f'{source_key}{chr(0)}{member}')[:32]}"


def import_export(
    *, store: Store, manifest_bytes: bytes, files: Mapping[str, bytes], parse: Parse = parse_restricted, isolated_pdf: Parse | None = None, imported_at: str,
    preflight: Callable[[], None] | None = None,
) -> Record:
    manifest = verify_bundle(manifest_bytes, files)
    snapshot_id = f"snp_{sha256(manifest_bytes)[:32]}"
    now = utc_ms(imported_at)
    # A wrong date in the future would make every later export look older.
    if now is not None and utc_ms(manifest["exported_at"]) > now + _SKEW_MS:
        refuse("export_from_future")

    def work() -> Record:
        if preflight is not None:
            preflight()
        store.sweep()
        index = store.load_index()
        done = next((s for s in index["snapshots"] if s["snapshot_id"] == snapshot_id), None)
        if done:
            return {"status": "already_imported", "snapshot_id": snapshot_id, "added": 0, "counts": done["counts"]}
        run = _Import(store, index, manifest, snapshot_id, imported_at, lambda m: _parse_member_record(m, files[m["path"]], parse, isolated_pdf), files)
        report = {**run.all(), "manifest_digest": sha256(manifest_bytes)}
        store.save_snapshot(snapshot_id, {**report, "manifest": manifest, "lines": run.lines})
        index["snapshots"].append({"snapshot_id": snapshot_id, "counts": report["counts"], "imported_at": imported_at})
        store.commit_index(index)
        return {"status": "imported", **report}

    return store.with_lock(work)


class _Import:
    """One export against one index. The index is changed in memory, and the caller commits it."""

    def __init__(
        self, store: Store, index: Record, manifest: Record, snapshot_id: str, imported_at: str, read: Callable[[Record], Record], files: Mapping[str, bytes],
    ) -> None:
        self._store, self._manifest, self._snapshot_id, self._imported_at = store, manifest, snapshot_id, imported_at
        self._index, self._records, self._read, self._files = index, index["records"], read, files
        self._exported_ms = utc_ms(manifest["exported_at"])
        self.counts, self.reasons, self.lines = dict.fromkeys(OUTCOMES, 0), {}, []
        self._changes = {"added": 0, "corrected": 0, "unchanged": 0}
        self._aliases = {a["id"]: a for a in index["aliases"]}
        self._place = {id: i for i, id in enumerate(self._records)}
        self._holders: dict[str, set[str]] = defaultdict(set)
        self._folder = FolderStanding(store.root / "drive-folder-catalog.json")
        for id, r in self._records.items():
            for v in r["versions"]:
                self._holders[v["object_digest"]].add(id)

    def all(self) -> Record:
        # Several revisions of one source go in by date, so that the newest one is current.
        members = sorted(self._manifest["members"], key=lambda m: (m["source_key"], utc_ms(m["modified_at"]) or 0))
        dates: dict[str, list[int | None]] = defaultdict(list)
        for m in members:
            dates[m["source_key"]].append(utc_ms(m["modified_at"]))
        # Without different dates nobody can tell which one that is.
        unordered = {k for k, d in dates.items() if len(d) > 1 and (None in d or len(set(d)) != len(d))}
        for i, m in enumerate(members):
            newest = i + 1 == len(members) or members[i + 1]["source_key"] != m["source_key"]
            self._member(m, newest, m["source_key"] in unordered)
        for a in self._index["aliases"]:
            a["candidates"] = sorted(set(a["candidates"]), key=u16)
        self._index["aliases"].sort(key=lambda a: u16(a["id"]))
        return {
            "schema": "dsi.intake-report.v1", "snapshot_id": self._snapshot_id, "members": len(members), "counts": self.counts, "reasons": self.reasons,
            **self._changes, "reconciles": sum(self.counts.values()) == len(members),
        }

    def _line(self, candidate_id: str, m: Record, outcome: str, reason: str | None, **more: Any) -> None:
        self.counts[outcome] += 1
        self.lines.append({"candidate_id": candidate_id, "object_digest": m["sha256"], "outcome": outcome, "reason": reason, **more})

    def _member(self, m: Record, newest: bool, unordered: bool) -> None:
        # One logical record for each source. Its versions are append-only.
        candidate_id = short_id("cnd", {"source": m["source_key"]})
        record = self._records.get(candidate_id)
        versions = record["versions"] if record else []
        last = versions[-1] if versions else None
        seen = (record or {}).get("last_exported_at") or (last["exported_at"] if last else None)
        eval_holdout = m.get("eval_holdout") is True or evaluation_path(m["path"])
        class_key = _class_key(m, eval_holdout)
        subject = {**m, "object_digest": m["sha256"], "catalogue_bound": bool(last and last.get("catalogue_bound"))}
        if not _shut(m) and not eval_holdout and not self._folder.permits(subject):
            reason = "catalogue_source_not_current"
            self.reasons[reason] = self.reasons.get(reason, 0) + 1
            self._line(candidate_id, m, "refused", reason)
            return

        same = lambda v: (
            v["object_digest"] == m["sha256"] and v["revision"] == m["revision"] and v["class_key"] == class_key
            and v.get("supersedes_ids", []) == m.get("supersedes", []) and v.get("aliases", []) == m.get("aliases", [])
        )
        known = next(filter(same, versions), None) if not newest else last if last and same(last) else None
        if known:
            if newest and self._exported_ms > utc_ms(seen):
                record["last_exported_at"] = self._manifest["exported_at"]
            self._changes["unchanged"] += 1
            self._line(candidate_id, m, known["outcome"], known["reason"], unchanged=True)
            return
        refused, unusable = self._conflict(m, versions, seen, unordered, eval_holdout)
        if refused:
            self.reasons[refused] = self.reasons.get(refused, 0) + 1
            self._line(candidate_id, m, "refused", refused)
            return
        p = {"outcome": "refused", "reason": unusable} if unusable and not _shut(m) else self._read(m)
        if p["reason"]:
            self.reasons[p["reason"]] = self.reasons.get(p["reason"], 0) + 1
        v = self._version(m, p, len(versions) + 1, class_key, eval_holdout)
        if p["outcome"] == "candidate":
            self._put_text(candidate_id, m, p, v)
        twins = sorted(self._holders[m["sha256"]] - {candidate_id}, key=self._place.__getitem__)
        if twins:
            v["same_content_as"] = twins
        self._changes["corrected" if versions else "added"] += 1
        self._records[candidate_id] = {"candidate_id": candidate_id, "last_exported_at": self._manifest["exported_at"], "versions": [*versions, v]}
        self._place.setdefault(candidate_id, len(self._place))
        self._holders[m["sha256"]].add(candidate_id)
        self._line(candidate_id, m, p["outcome"], p["reason"])

    def _conflict(self, m: Record, versions: list[Record], seen: str | None, unordered: bool, eval_holdout: bool) -> tuple[str | None, str | None]:
        """(why the member changes nothing, why its text cannot be used although its label still counts)."""
        last = versions[-1] if versions else None
        # An evaluation label ends the old text, whatever is wrong with the rest. So does a label that shuts the source.
        stops = m.get("eval_holdout") is True
        strict = _shut(m) or stops
        if unordered and not strict:
            return "revision_order_unknown", None
        # An older export must not undo a newer one.
        age = self._exported_ms - utc_ms(seen) if last and last["snapshot_id"] != self._snapshot_id else 1
        if age < 0:
            return "older_export", None
        # An older revision that turns up later must not become the current one.
        dated = [utc_ms(v["modified_at"]) for v in versions if v["modified_at"]]
        older = bool(last and m["revision"] != last["revision"] and dated) and (m["modified_at"] is None or utc_ms(m["modified_at"]) < max(dated))
        if older and not strict:
            return "older_revision", None
        # One revision has one content. The new bytes are refused, but a stricter label still ends the old text.
        conflict = any(v["revision"] == m["revision"] and v["object_digest"] != m["sha256"] and v["outcome"] not in ("withheld", "held") for v in versions)
        if conflict and not strict:
            return "revision_content_conflict", None
        if age == 0 and not _shut(m) and _looser(last, m, eval_holdout):
            return "older_export", None
        return None, "revision_content_conflict" if conflict else "older_revision" if older else "revision_order_unknown" if unordered else None

    def _version(self, m: Record, p: Record, number: int, class_key: str, eval_holdout: bool) -> Record:
        parent_scope = self._folder.scope_of(m["parent_key"])
        return {
            "version": number, "revision": m["revision"], "object_digest": m["sha256"], "class_key": class_key, "outcome": p["outcome"], "reason": p["reason"],
            "source_key": m["source_key"], "parent_key": m["parent_key"], "modified_at": m["modified_at"], "access_class": m["access_class"],
            "source_state": m["source_state"], "original_ids": m.get("original_ids", []), "supersedes_ids": m.get("supersedes", []),
            "aliases": m.get("aliases", []), "snapshot_id": self._snapshot_id, "imported_at": self._imported_at,
            "exported_at": self._manifest["exported_at"], "exported_by": self._manifest["exported_by"], "parser": PARSER_VERSION,
            "normalization": NORMALIZATION_VERSION,
            **({"family": m["family"]} if truthy(m.get("family")) else {}),
            **({"attribution": m["attribution"]} if "attribution" in m else {}),
            **({"catalogue_bound": True} if self._folder.known(m["source_key"]) else {}),
            **({"catalogue_parent_scope": parent_scope} if parent_scope is not None else {}),
            **({"eval_holdout": True} if eval_holdout else {}),
            **({"open_tabs": _open_tabs(m)} if "tabs" in m else {}),
        }

    def _put_text(self, candidate_id: str, m: Record, p: Record, v: Record) -> None:
        """Stores the original and its text, and completes the version."""
        put = lambda text: self._store.put_object(utf8(text))["digest"]
        self._store.put_object(self._files[m["path"]])
        documents = [
            {**{k: x for k, x in d.items() if k != "text"}, "source_key": member_key(m["source_key"], d["member"]), "text_digest": put(d["text"])}
            for d in p["documents"]
        ]
        inside = [d["source_key"] for d in documents if d["member"] is not None]
        v |= {
            **({"member_keys": inside} if inside else {}), "media": p["media"], "notes": p["notes"], **({"tabs": p["tabs"]} if "tabs" in p else {}),
            "documents_digest": put(canonical(documents)), "segment_count": sum(len(d["segments"]) for d in documents), "duplicate_ids": p["duplicate_ids"],
            **({"invalid_ids": p["invalid_ids"]} if "invalid_ids" in p else {}),
        }
        for id in [*m.get("original_ids", []), *(x for d in documents for s in d["segments"] for x in s["original_ids"])]:
            if id not in self._aliases:
                self._aliases[id] = {"id": id, "candidates": []}
                self._index["aliases"].append(self._aliases[id])
            self._aliases[id]["candidates"].append(candidate_id)


def _class_key(m: Record, eval_holdout: bool) -> str:
    """Classification is part of the version: a source that becomes withheld must not keep serving."""
    family = m.get("family")
    return sha256(stringify([
        m["access_class"], m["parent_key"], m["disposition"], m["source_state"], m.get("tabs"), m.get("original_ids", []), eval_holdout, family,
        PARSER_VERSION, NORMALIZATION_VERSION, *([m["attribution"]] if "attribution" in m else []),
    ]))


def _documents_of(store: Store, v: Record) -> list[Record]:
    return json.loads(store.read_object(v["documents_digest"])) if v["outcome"] == "candidate" else []


def _wide_text(store: Store, d: Record) -> str:
    return wide(store.read_object(d["text_digest"]).decode("utf-8").removeprefix("\ufeff"))


class _Ancestry:
    """Every source above another one. Revoking any of them has to reach the passages below."""

    def __init__(self, records: Record, folder: FolderStanding) -> None:
        self.current = {r["versions"][-1]["source_key"]: r["versions"][-1] for r in records.values()}
        self._container = {k: v["source_key"] for r in records.values() for v in r["versions"] for k in v.get("member_keys", ())}
        self.folder = folder

    def above(self, v: Record) -> list[str]:
        """The source itself first."""
        keys, parent = {v["source_key"]: None}, v["parent_key"]
        while parent and parent not in keys:
            keys[parent] = None
            parent = self._container.get(parent) or self.current.get(parent, {}).get("parent_key")
        return list(keys)

    def _bound_parent(self, v: Record) -> bool:
        parent = v["parent_key"]
        if not self.folder.known(parent):
            return "catalogue_parent_scope" not in v
        scope = self.folder.scope_of(parent)
        return scope is not None and v.get("catalogue_parent_scope") == scope

    def unavailable(self, version: Record, keys: list[str]) -> bool:
        if not self._bound_parent(version):
            return True
        for key in keys:
            v = self.current.get(key)
            if self.folder.known(key) and (v is None or v["outcome"] != "candidate"):
                return True
            if v is not None and (v["outcome"] in ("held", "withheld") or not self.folder.permits(v) or not self._bound_parent(v)):
                return True
        return False


def list_candidates(store: Store, *, candidate_id: str | None = None) -> list[Record]:
    """Current candidate passages, for the release builder.

    The latest version decides: when it is withheld, held or corrupt, an older one does not stand in.
    """
    records, out = store.load_index()["records"], []
    ancestry = _Ancestry(records, FolderStanding(store.root / "drive-folder-catalog.json"))
    # The same bytes are the same answers under every name. This is decided here and not stored, so a later mark and a corrected one both count.
    marked = {x["object_digest"] for r in records.values() if (x := r["versions"][-1]).get("eval_holdout")} - {sha256(b"")}
    for r in records.values() if candidate_id is None else filter(None, [records.get(candidate_id)]):
        v = r["versions"][-1]
        if v["outcome"] != "candidate":
            continue
        ancestors = ancestry.above(v)
        parents = [ancestry.current[k] for k in ancestors if k in ancestry.current]
        # What was derived from a withheld source is withheld with it.
        if ancestry.unavailable(v, ancestors):
            continue
        version = {**v, "access_class": max((x["access_class"] for x in parents), key=_ACCESS_ORDER.index)}
        holdout = v["object_digest"] in marked or any(x.get("eval_holdout") for x in parents)
        for d in _documents_of(store, v):
            text = _wide_text(store, d)
            out += [_candidate(r["candidate_id"], version, d, s, narrow(text[s["start"] : s["end"]]), ancestors, holdout) for s in d["segments"]]
    return out


def _candidate(candidate_id: str, v: Record, d: Record, s: Record, passage: str, ancestors: list[str], holdout: bool) -> Record:
    range = s.get("range")
    member = d["member"]
    locator = {**range} if range and "part" not in s else {"start_char": s["start"], "end_char": s["end"]}
    return {
        "candidate_id": candidate_id, "version": v["version"], "text": passage, "passage_digest": sha256(passage), "part": s.get("part", 1),
        "parts": s.get("parts", 1),
        "citation": assert_contract("citation", {
            "schema": "dsi.citation.v1", "kind": "document", "source_id": d["source_key"], "revision": v["revision"],
            "object_digest": d["object_digest"], "text_digest": d["text_digest"], "locator": locator,
        }),
        **({"range": range} if range else {}), **({} if member is None else {"member": member, "parent_source_id": v["source_key"]}),
        "lineage": sorted({d["source_key"], *ancestors}), "original_ids": s["original_ids"] or v["original_ids"], "source_state": s["source_state"],
        "access_class": v["access_class"], "modified_at": v["modified_at"], "imported_at": v["imported_at"], "exported_by": v["exported_by"],
        "normalization": v["normalization"],
        **{k: v[k] for k in ("family", "attribution") if k in v},
        **({"eval_holdout": True} if holdout or evaluation_path(member) else {}),
        **({"injection_suspect": True} if s.get("injection_suspect") else {}),
    }


def current_candidate(store: Store, c: Record) -> Record | None:
    """The candidate as the store has it now, or None when it was corrected, withheld or removed."""
    want = canonical(c["citation"])
    return next((x for x in list_candidates(store, candidate_id=c["candidate_id"]) if canonical(x["citation"]) == want), None)


def resolve_citation(store: Store, citation: Record) -> str | None:
    """Resolve the exact text of a stored citation while its source and lineage remain open.

    All of source, revision, original bytes and normalized text must match.
    """
    c = assert_contract("citation", citation)
    if c["kind"] != "document":
        refuse("citation_not_a_document")
    want, locator = (c["source_id"], c["object_digest"], c["text_digest"]), c["locator"]
    records = store.load_index()["records"]
    folder = FolderStanding(store.root / "drive-folder-catalog.json")
    ancestry = _Ancestry(records, folder)
    for r in records.values():
        current = r["versions"][-1]
        if ancestry.unavailable(current, ancestry.above(current)):
            continue
        for v in r["versions"]:
            if v["revision"] != c["revision"] or not folder.permits(v, historical=True) or ancestry.unavailable(v, ancestry.above(v)):
                continue
            d = next((d for d in _documents_of(store, v) if (d["source_key"], d["object_digest"], d["text_digest"]) == want), None)
            if d is None:
                continue
            text = _wide_text(store, d)
            if "start_char" in locator:
                return narrow(text[locator["start_char"] : locator["end_char"]]) if locator["end_char"] <= len(text) else None
            hits = [s for s in d["segments"] if s.get("range") and s["range"].get("tab") == locator["tab"] and s["range"]["range"] == locator["range"]]
            return narrow(text[hits[0]["start"] : hits[-1]["end"]]) if hits else None
    return None


def resolve_original_id(store: Store, id: str) -> Record:
    """An original research ID: resolved to one record, ambiguous (split alias) or unknown. Never a guess."""
    a = next((a for a in store.load_index()["aliases"] if a["id"] == id), None)
    if a is None:
        return {"status": "unknown"}
    if len(a["candidates"]) == 1:
        return {"status": "resolved", "candidate_id": a["candidates"][0]}
    return {"status": "ambiguous", "candidates": a["candidates"]}
