"""Compares two offline snapshots of the sources that we follow. Nothing here fetches anything."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..core.canonical import canonical, digest, u16
from ..core.errors import refuse
from ..core.kit import PRIVATE_LOCATION, has_exactly, is_digest, normalize_text
from ..core.times import is_utc, utc_ms
from ._url import is_https

_ID = re.compile(r"[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*")
_SOURCE = (
    "id", "record_id", "protocol_id", "title", "url", "first_party", "upstream_group", "version", "digest", "published_at", "retrieved_at",
    "last_verified_at", "rights", "facts",
)
RIGHTS = ("cleared", "metadata-only", "unknown", "refused")
Source = Mapping[str, Any]


def _is_id(x: object) -> bool:
    return isinstance(x, str) and len(x) <= 128 and _ID.fullmatch(x) is not None


def _is_date(x: object) -> bool:
    return x is None or is_utc(x)


def _is_fact(f: object) -> bool:
    return has_exactly(f, ("subject", "name", "value")) and _is_id(f["subject"]) and _is_id(f["name"]) and not isinstance(f["value"], dict)


def _fault(x: Any, seen: set[str], taken_at: int) -> str | None:
    """The part of a source that is malformed, or None. The text of the source is not repeated."""
    if not has_exactly(x, _SOURCE) or not _is_id(x["id"]) or x["id"] in seen or not (x["record_id"] is None or _is_id(x["record_id"])):
        return "identity"
    if not _is_id(x["protocol_id"]) or not _is_id(x["upstream_group"]):
        return "identity"
    if not isinstance(x["title"], str) or not isinstance(x["version"], str) or not is_digest(x["digest"]) or not isinstance(x["first_party"], bool):
        return "fields"
    if x["url"] is not None:
        if not isinstance(x["url"], str) or not is_https(x["url"]):
            return "url"
        if PRIVATE_LOCATION.search(x["url"]):
            return "private location"
    retrieved = utc_ms(x["retrieved_at"])
    if not _is_date(x["published_at"]) or not _is_date(x["last_verified_at"]) or retrieved is None or retrieved > taken_at:
        return "dates"
    rights = x["rights"]
    if not has_exactly(rights, ("status", "expires_at")) or rights["status"] not in RIGHTS or not _is_date(rights["expires_at"]):
        return "rights"
    return None if isinstance(x["facts"], list) and all(map(_is_fact, x["facts"])) else "facts"


def check_snapshot(s: Any) -> dict[str, Any]:
    """A snapshot: {schema: "dsi.source-snapshot.v1", id, taken_at, sources}. facts: [{subject, name, value}]."""
    if not has_exactly(s, ("schema", "id", "taken_at", "sources")) or s["schema"] != "dsi.source-snapshot.v1" or not _is_id(s["id"]):
        refuse("snapshot_malformed", "fields")
    taken_at, seen = utc_ms(s["taken_at"]), set()
    if taken_at is None or not isinstance(s["sources"], list):
        refuse("snapshot_malformed", "fields")
    for i, x in enumerate(s["sources"]):
        if fault := _fault(x, seen, taken_at):
            refuse("snapshot_malformed", f"source {i}: {fault}")
        seen.add(x["id"])
    return s


def rights_at(source: Source, at: str) -> str:
    rights = source["rights"]
    if rights["status"] != "cleared":
        return rights["status"]
    ends, now = utc_ms(rights["expires_at"]), utc_ms(at)
    return "expired" if ends is not None and now is not None and ends <= now else "cleared"


def _origin_of(s: Source) -> tuple[str, str]:
    """One document published in several places counts once."""
    return s["upstream_group"], s["digest"]


class _Report:
    """Collects changes. Mirrors of one origin give one change with several source IDs."""

    def __init__(self) -> None:
        self.changes: list[dict[str, Any]] = []
        self._first: dict[tuple[str, tuple[str, str]], dict[str, Any]] = {}

    def add(self, kind: str, s: Source, **extra: Any) -> None:
        first = self._first.get((kind, _origin_of(s)))
        if first:
            first["source_ids"].append(s["id"])
            return
        c = {
            "kind": kind, "source_ids": [s["id"]], "upstream_group": s["upstream_group"], "protocol_id": s["protocol_id"],
            "to": {"version": s["version"], "digest": s["digest"]}, **extra,
        }
        self._first[(kind, _origin_of(s))] = c
        self.changes.append(c)


class _Vanished:
    """Sources that are gone, to be found again under another ID by their bytes or their address."""

    def __init__(self, sources: Iterable[Source]) -> None:
        self._sources = list(sources)
        self._by: dict[tuple[str, str], int] = {}
        for i, s in enumerate(self._sources):
            self._by.setdefault(("digest", s["digest"]), i)
            if s["url"] is not None:
                self._by.setdefault(("url", s["url"]), i)

    def twin(self, s: Source) -> Source | None:
        places = [i for k in ("digest", "url") if s[k] is not None and (i := self._by.get((k, s[k]))) is not None]
        return self._sources[min(places)] if places else None


def _compare(report: _Report, p: Source, s: Source, *, known: bool, before: str, after: str) -> None:
    """The changes of one source that both snapshots have."""
    if not known and (p["digest"] != s["digest"] or p["version"] != s["version"]):
        report.add("changed", s, **{"from": {"version": p["version"], "digest": p["digest"]}, "facts": _fact_changes(p, s)})
    if rights_at(p, before) == "cleared" and rights_at(s, after) not in ("cleared", "expired"):
        report.add("rights_changed", s, **{"from": {"status": p["rights"]["status"]}})
    same_text = p["digest"] == s["digest"] and p["version"] == s["version"]
    if p["upstream_group"] != s["upstream_group"] or (p["published_at"] != s["published_at"] and same_text):
        report.add("provenance_changed", s, **{"from": {"upstream_group": p["upstream_group"], "published_at": p["published_at"]}})
    if p["protocol_id"] != s["protocol_id"] or normalize_text(p["title"]) != normalize_text(s["title"]):
        report.add("renamed", s, **{"from": {"source_id": p["id"], "protocol_id": p["protocol_id"]}})


def diff_snapshots(before: Any, after: Any, *, withdrawn: Iterable[str] = ()) -> dict[str, Any]:
    """Changes between two snapshots. withdrawn: source or record IDs that no longer count.

    A changed version is only a reason to look. It never replaces the old evidence.
    """
    check_snapshot(before)
    check_snapshot(after)
    if (utc_ms(after["taken_at"]) or 0) < (utc_ms(before["taken_at"]) or 0):
        refuse("snapshots_out_of_order")
    gone = set(withdrawn)

    def live(s: dict[str, Any]) -> list[Source]:
        return sorted((x for x in s["sources"] if x["id"] not in gone and x["record_id"] not in gone), key=lambda x: u16(x["id"]))

    old, now, report = live(before), live(after), _Report()
    was, is_, origins = {s["id"]: s for s in old}, {s["id"] for s in now}, {_origin_of(s) for s in old}
    vanished = _Vanished(s for s in old if s["id"] not in is_)
    for s in now:
        p = was.get(s["id"])
        if p is not None:
            # A mirror that catches up with an origin we already have is not news. A first-party source that goes back is.
            known = not s["first_party"] and p["digest"] != s["digest"] and _origin_of(s) in origins
            _compare(report, p, s, known=known, before=before["taken_at"], after=after["taken_at"])
        elif twin := vanished.twin(s):
            report.add("possible_rename", s, **{"from": {"source_id": twin["id"], "protocol_id": twin["protocol_id"]}})
        elif _origin_of(s) not in origins:
            report.add("added", s)
    renamed = {c["from"]["source_id"] for c in report.changes if c["kind"] == "possible_rename"}
    for s in old:
        if s["id"] not in is_ and s["id"] not in renamed:
            report.add("missing", s)
    return {"schema": "dsi.snapshot-diff.v1", "from": digest(before), "to": digest(after), "changes": report.changes, "conflicts": _fact_conflicts(now)}


def _same_value(a: Any, b: Any) -> bool:
    """A list counts as changed whenever its source changed. Then a person looks at it, and nothing is lost."""
    return not isinstance(a, list) and not isinstance(b, list) and canonical(a) == canonical(b)


def _fact_changes(a: Source, b: Source) -> list[dict[str, str]]:
    old = {(f["subject"], f["name"]): f["value"] for f in a["facts"]}
    changed = (f for f in b["facts"] if (k := (f["subject"], f["name"])) not in old or not _same_value(old[k], f["value"]))
    return [{"subject": f["subject"], "name": f["name"]} for f in changed]


def _fact_conflicts(sources: Sequence[Source]) -> list[dict[str, Any]]:
    """Facts for which sources give different values.

    One group in independent_groups means two copies of one origin. No value is preferred, and a newer date does not win.
    """
    facts: dict[tuple[str, str], list[tuple[Source, str]]] = {}
    for s in sources:
        for f in s["facts"]:
            facts.setdefault((f["subject"], f["name"]), []).append((s, canonical(f["value"])))
    out = []
    for (subject, name), given in sorted(facts.items(), key=lambda x: u16(canonical(list(x[0])))):
        if len({value for _, value in given}) < 2:
            continue
        out.append({
            "subject": subject, "name": name, "protocol_id": given[0][0]["protocol_id"], "source_ids": [s["id"] for s, _ in given],
            "independent_groups": sorted({s["upstream_group"] for s, _ in given}, key=u16),
            "values_digest": digest(sorted((value for _, value in given), key=u16)),
        })
    return out
