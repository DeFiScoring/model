"""Release manifest and revocation notice: build, check and succession. Pure.

Wire-compatible with intel.release-manifest v1 and intel.revocation-notice v1.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from itertools import pairwise
from types import MappingProxyType
from typing import Any, NoReturn

from ...core.canonical import canonical, sha256
from ...core.errors import refuse
from ...core.jsre import js
from ...core.kit import has_exactly, is_int
from ._values import HEX, SHA, matches, ms, one, parse_json, text_order
from .envelope import parse_canonical
from .record import RECORD_ID, check_record, record_id

_DAY = 86_400_000
LIMITS: Mapping[str, int] = MappingProxyType({
    "manifest_validity_ms": 30 * _DAY, "notice_validity_ms": 2 * _DAY, "skew_ms": 300_000, "objects": 5000,
    "object_bytes": 256 * 1024, "total_bytes": 64 * 1024 * 1024, "entries": 10_000,
})
_REASONS = ("poisoned", "secret-leak", "rights-withdrawn", "incorrect", "superseded", "compromised-key", "other")
_CHANNEL = js(r"^[a-z][a-z0-9-]{1,63}$")
_RELEASE_ID = js(r"^rel_[A-Za-z0-9_-]{4,60}$")
_RECORD_SCHEMA = '{"schema":"intel.knowledge-record","version":1}'


def _positive(n: object) -> bool:
    return is_int(n, 1)


def _link(p: object) -> bool:
    return has_exactly(p, ["generation", "manifest_sha256"]) and _positive(p["generation"]) and matches(HEX, p["manifest_sha256"])  # type: ignore[index]


def build_release(*, simulated: bool = False, **release: Any) -> dict[str, Any]:
    """A release for tests. It asks nobody whether the records were admitted, so it exists only in the channel "synthetic".

    Every other release comes from build_proven_release() in gate.py.
    """
    if simulated is not True or release.get("channel") != "synthetic":
        refuse("admission_not_proven", "use build_proven_release()")
    return assemble_release(**release)


def assemble_release(
    *, channel: str, generation: int, records: Sequence[Any], created_at: str, expires_at: str, release_id: str, previous: Any = None,
) -> dict[str, Any]:
    """{manifest, objects: {hex digest: bytes}}. Objects are content-addressed, so equal records always give equal bytes.

    Only for build_release() and gate.py: it checks no admission.
    """
    objects: dict[str, bytes] = {}
    entries = []
    ids = {r["record_id"] for r in records}
    for r in records:
        check_record(r)
        if not ids.issuperset(r["depends_on"]):
            refuse("release_dangling_dependency")
        data = canonical(r).encode()
        parse_canonical(data, "record_malformed")  # found here, and not after the generation number is used
        hex_ = sha256(data)
        objects[hex_] = data
        entries.append({
            "admission": dict(r["provenance"]), "class": r["class"], "digest": f"sha256:{hex_}", "record_id": r["record_id"], "size": len(data),
        })
    manifest = {
        "schema": "intel.release-manifest", "version": 1, "channel": channel, "generation": generation, "release_id": release_id,
        "previous": previous, "record_schema": {"schema": "intel.knowledge-record", "version": 1}, "created_at": created_at,
        "expires_at": expires_at, "objects": sorted(entries, key=lambda e: e["digest"]),
    }
    return {"manifest": check_manifest(manifest, channel=channel, at=ms(created_at)), "objects": objects}


def _bad_manifest(what: str) -> NoReturn:
    refuse("manifest_malformed", what)


def _canonical_or_none(value: Any) -> str | None:
    try:
        return canonical(value)
    except TypeError:
        return None


def _check_window(kind: str, start: float, end: float, longest: int, at: float) -> None:
    if end - start > longest:
        refuse(f"{kind}_validity_too_long")
    if start > at + LIMITS["skew_ms"]:
        refuse(f"{kind}_not_yet_valid")
    if at >= end:
        refuse(f"{kind}_expired")


def check_manifest(m: Any, *, channel: str, at: float) -> dict[str, Any]:
    fields = ["channel", "created_at", "expires_at", "generation", "objects", "previous", "record_schema", "release_id", "schema", "version"]
    if not has_exactly(m, fields) or m["schema"] != "intel.release-manifest" or not one(m["version"]):
        _bad_manifest("fields")
    if (
        not matches(_CHANNEL, m["channel"]) or not _positive(m["generation"]) or not matches(_RELEASE_ID, m["release_id"])
        or _canonical_or_none(m["record_schema"]) != _RECORD_SCHEMA
    ):
        _bad_manifest("header")
    if m["channel"] != channel:
        refuse("wrong_channel")
    if m["previous"] is not None and not (_link(m["previous"]) and m["previous"]["generation"] < m["generation"]):
        _bad_manifest("previous")
    start, end = ms(m["created_at"]), ms(m["expires_at"])
    if not start < end:
        _bad_manifest("dates")
    _check_window("manifest", start, end, LIMITS["manifest_validity_ms"], at)
    objects = m["objects"]
    if not isinstance(objects, list) or len(objects) > LIMITS["objects"]:
        _bad_manifest("objects")
    total = 0
    for o in objects:
        if (
            not has_exactly(o, ["admission", "class", "digest", "record_id", "size"]) or not matches(SHA, o["digest"])
            or not matches(RECORD_ID, o["record_id"]) or o["class"] != "admitted-knowledge"
            or not has_exactly(o["admission"], ["candidate_id", "decision_id"])
        ):
            _bad_manifest("object")
        if not _positive(o["size"]) or o["size"] > LIMITS["object_bytes"]:
            _bad_manifest("object size")
        total += o["size"]
        if total > LIMITS["total_bytes"]:
            _bad_manifest("object size")
    digests = [o["digest"] for o in objects]
    if any(a >= b for a, b in pairwise(digests)) or len({o["record_id"] for o in objects}) != len(objects):
        _bad_manifest("objects are not sorted and unique")
    return m


def _by_record(r: Mapping[str, Any]) -> tuple[bytes, bytes]:
    """Order and identity of revoked records: by ID, and the entry for all versions before those for one version."""
    return text_order(r.get("record_id")), text_order(r.get("digest"))


def _entries(n: Mapping[str, Any]) -> set[Any]:
    return {g["generation"] for g in n["revoked_generations"]} | {(r["record_id"], r["digest"]) for r in n["revoked_records"]}


def _bad_notice(what: str) -> NoReturn:
    refuse("notice_malformed", what)


def _generation_entry(g: Any) -> bool:
    return has_exactly(g, ["generation", "reason_code"]) and _positive(g["generation"]) and g["reason_code"] in _REASONS


def _record_entry(r: Any) -> bool:
    return (
        has_exactly(r, ["digest", "reason_code", "record_id"]) and matches(RECORD_ID, r["record_id"])
        and (r["digest"] is None or matches(SHA, r["digest"])) and r["reason_code"] in _REASONS
    )


def check_notice(n: Any, *, channel: str, at: float) -> dict[str, Any]:
    fields = [
        "channel", "expires_at", "issued_at", "min_generation", "previous_notice_sha256", "revoked_generations", "revoked_records",
        "rollback_to", "schema", "sequence", "version",
    ]
    if not has_exactly(n, fields) or n["schema"] != "intel.revocation-notice" or not one(n["version"]):
        _bad_notice("fields")
    if not matches(_CHANNEL, n["channel"]) or not _positive(n["sequence"]) or not _positive(n["min_generation"]):
        _bad_notice("header")
    if n["channel"] != channel:
        refuse("wrong_channel")
    previous = n["previous_notice_sha256"]
    if (n["sequence"] == 1) != (previous is None) or (previous is not None and not matches(HEX, previous)):
        _bad_notice("previous")
    start, end = ms(n["issued_at"]), ms(n["expires_at"])
    if not start < end:
        _bad_notice("dates")
    _check_window("notice", start, end, LIMITS["notice_validity_ms"], at)
    generations, records = n["revoked_generations"], n["revoked_records"]
    if not isinstance(generations, list) or not isinstance(records, list) or len(generations) + len(records) > LIMITS["entries"]:
        _bad_notice("lists")
    if not all(_generation_entry(g) for g in generations):
        _bad_notice("generation entry")
    if not all(_record_entry(r) for r in records):
        _bad_notice("record entry")
    numbers, keys = [g["generation"] for g in generations], [_by_record(r) for r in records]
    if any(a >= b for a, b in pairwise(numbers)) or any(a >= b for a, b in pairwise(keys)):
        _bad_notice("lists are not sorted and unique")
    to = n["rollback_to"]
    if to is not None and not (_link(to) and not generation_revoked(n, to["generation"])):
        _bad_notice("rollback target")
    return n


def generation_revoked(n: Mapping[str, Any], generation: int) -> bool:
    return generation < n["min_generation"] or any(x["generation"] == generation for x in n["revoked_generations"])


def check_succession(prev: Mapping[str, Any] | None, next: Mapping[str, Any]) -> bool:
    """Notices are cumulative. A successor may add entries and never drops one. Returns True when it is the same notice.

    Both arguments are {notice, sha256}.
    """
    if not prev:
        return False
    a, b = prev["notice"], next["notice"]
    if b["sequence"] < a["sequence"]:
        refuse("notice_rollback")
    if b["sequence"] == a["sequence"]:
        return prev["sha256"] == next["sha256"] or refuse("notice_equivocation")
    if b["sequence"] == a["sequence"] + 1 and b["previous_notice_sha256"] != prev["sha256"]:
        refuse("notice_chain_mismatch")
    if b["min_generation"] < a["min_generation"] or not _entries(a) <= _entries(b):
        refuse("notice_drops_entry")
    return False


def outdated(records: Iterable[Mapping[str, Any]], candidates: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Records that no longer match the source store.

    The passage was corrected, withheld, held or removed, or it has another access class, source state, parent or
    evaluation label. For new labels only this version of the record is revoked, so the passage can be admitted again
    under the same ID. candidates: list_candidates(store). Pass the result to build_notice() as add["records"].
    """
    now = {record_id(c): c for c in candidates if c["access_class"] != "withheld"}
    out: list[dict[str, Any]] = []
    for r in records:
        c, d = now.get(r["record_id"]), r["data"]
        if c is None:
            out.append({"record_id": r["record_id"], "reason_code": "superseded"})
            continue
        same = [c["access_class"], c["source_state"], c["lineage"]] == [d["access_class"], d["source_state"], parse_json(d["lineage"])]
        if c.get("eval_holdout") or not same:
            out.append({"record_id": r["record_id"], "digest": f"sha256:{sha256(canonical(r))}", "reason_code": "superseded"})
    return out


_NOTHING: Mapping[str, Any] = MappingProxyType({})
_LISTED = {"records": "record_id", "sources": "source_id", "generations": "generation"}


def _check_additions(add: Any) -> None:
    """A misspelled field would give a valid notice that revokes nothing."""
    good = isinstance(add, Mapping) and all(
        name in _LISTED and isinstance(xs, list | tuple) and all(isinstance(x, Mapping) and _LISTED[name] in x and "reason_code" in x for x in xs)
        for name, xs in add.items()
    )
    if not good:
        refuse("revocation_malformed")


def build_notice(
    *, channel: str, issued_at: str, expires_at: str, previous: Mapping[str, Any] | None = None, add: Any = _NOTHING, min_generation: int = 1,
    rollback_to: Any = None, records: Sequence[Mapping[str, Any]] = (), **unknown: Any,
) -> dict[str, Any]:
    """The next notice, for the offline signing ceremony.

    add: {records: [{record_id, reason_code, digest?}], sources: [{source_id, reason_code}], generations: [{generation, reason_code}]}.
    Without add the notice only renews the earlier ones, because each expires after two days at most. Pass records for
    single IDs too: only then is an ID that no release holds refused. A source reaches every record below it. For that,
    records has to contain every record that was ever released.
    """
    if unknown:
        refuse("revocation_malformed")
    _check_additions(add)
    if not is_int(min_generation):
        _bad_notice("header")
    before = previous["notice"] if previous else {"sequence": 0, "min_generation": 1, "revoked_generations": [], "revoked_records": []}
    revoked_records, revoked_generations = list(before["revoked_records"]), list(before["revoked_generations"])
    # An entry that was made once keeps its first reason.
    have = {(r["record_id"], r["digest"]) for r in revoked_records}

    def revoke(record: Any, reason: Any, one_version: Any = None) -> None:
        entry = {"digest": one_version, "reason_code": reason, "record_id": record}
        if isinstance(record, str) and (one_version is None or isinstance(one_version, str)):
            if (record, one_version) in have:
                return
            have.add((record, one_version))
        # What is not text is added all the same, so that the final check refuses it.
        revoked_records.append(entry)

    named, sources = add.get("records", ()), add.get("sources", ())
    released = [r["record_id"] for r in records]
    # With the released records at hand, an ID that none of them has is a typing error.
    if released and any(r["record_id"] not in released for r in named):
        refuse("revocation_matches_nothing", "no released record has this ID")
    for r in named:
        revoke(r["record_id"], r["reason_code"], r.get("digest"))
    if sources and not released:
        refuse("revocation_needs_records", "a source cannot be found without the records")
    above = [(r["record_id"], parse_json(r["data"]["lineage"])) for r in records] if sources else []
    for s in sources:
        below = [i for i, lineage in above if s["source_id"] in lineage]
        if not below:
            refuse("revocation_matches_nothing", "no released record comes from this source")
        for i in below:
            revoke(i, s["reason_code"])
    for g in add.get("generations", ()):
        n = g["generation"]
        if not is_int(n) or all(x["generation"] != n for x in revoked_generations):
            revoked_generations.append({"generation": n, "reason_code": g["reason_code"]})
    notice = {
        "schema": "intel.revocation-notice", "version": 1, "channel": channel, "sequence": before["sequence"] + 1,
        "previous_notice_sha256": previous["sha256"] if previous else None, "issued_at": issued_at, "expires_at": expires_at,
        "min_generation": max(before["min_generation"], min_generation),
        "revoked_generations": sorted(revoked_generations, key=lambda g: g["generation"] if is_int(g["generation"]) else 0),
        "revoked_records": sorted(revoked_records, key=_by_record), "rollback_to": rollback_to,
    }
    return check_notice(notice, channel=channel, at=ms(issued_at))


def dead_records(items: Sequence[Mapping[str, Any]], notice: Mapping[str, Any], also: AbstractSet[str] = frozenset()) -> set[str]:
    """IDs that must not be served: revoked records, and everything that depends on a revoked or missing record.

    items: [{record, digest}]. `also` adds other roots.
    """
    ids = {r["record_id"] for r in notice["revoked_records"] if r["digest"] is None}
    digests = {r["digest"] for r in notice["revoked_records"] if r["digest"] is not None}
    present = {x["record"]["record_id"] for x in items}
    dead: set[str] = set()
    below: dict[str, list[str]] = {}
    for x in items:
        r = x["record"]
        i = r["record_id"]
        if i in ids or i in also or x["digest"] in digests or any(d in ids or d not in present for d in r["depends_on"]):
            dead.add(i)
        for d in r["depends_on"]:
            below.setdefault(d, []).append(i)
    queue = list(dead)
    while queue:
        for i in below.get(queue.pop(), ()):
            if i not in dead:
                dead.add(i)
                queue.append(i)
    return dead
