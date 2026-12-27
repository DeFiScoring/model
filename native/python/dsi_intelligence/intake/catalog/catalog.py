"""Private, append-only history of what was captured. Pure: the caller stores it outside Git.

Corrections are appended. Nothing is rewritten.
"""

from __future__ import annotations

from typing import Any

from ...core.canonical import digest, u16
from ...core.errors import refuse
from ...core.kit import same_identity
from ...core.times import is_utc, utc_ms

Catalog = dict[str, Any]
Entry = dict[str, Any]


def create_catalog() -> Catalog:
    return {"schema": "dsi.drive-catalog.v1", "version": 1, "log": []}


def history_of(c: Catalog, key: str) -> list[Entry]:
    return [e for e in c["log"] if e["source_key"] == key and e["type"] == "revision"]


def current_of(c: Catalog, key: str) -> Entry | None:
    history = history_of(c, key)
    return history[-1] if history else None


def record_capture(c: Catalog, entry: Entry) -> dict[str, Any]:
    """entry: {source_key, name, revision, digest, modified_at, captured_at, parent_key, lineage, access_class}"""
    for k in ("source_key", "digest", "captured_at"):
        if not isinstance(entry.get(k), str):
            refuse("catalog_entry", k)
    if not is_utc(entry["captured_at"]):
        refuse("catalog_entry", "captured_at")
    history = history_of(c, entry["source_key"])
    current = history[-1] if history else None
    # One revision token must name one content. Two would make the citation ambiguous.
    if entry.get("revision") and any(h.get("revision") == entry["revision"] and h["digest"] != entry["digest"] for h in history):
        return {"status": "conflict", "reason": "revision_content_conflict"}
    # Equal bytes with another class, name or place are news too: a source can become withheld without an edit.
    same_bytes = current is not None and current["digest"] == entry["digest"]
    if same_bytes and all(current.get(k) == entry.get(k) for k in ("access_class", "name", "parent_key", "revision")):
        return {"status": "duplicate", "seq": current["seq"]}
    if current and utc_ms(entry["captured_at"]) < utc_ms(current["captured_at"]):
        return {"status": "conflict", "reason": "older_than_current"}
    log = c["log"]
    seq = len(log)
    log.append({**entry, "type": "revision", "seq": seq, "supersedes": current["seq"] if current else None})
    twins = list(dict.fromkeys(
        e["source_key"] for e in log if e["type"] == "revision" and e["digest"] == entry["digest"] and e["source_key"] != entry["source_key"]
    ))
    for other in twins:
        log.append({"type": "alias_candidate", "seq": len(log), "source_key": entry["source_key"], "other": other, "reason": "same_content", "decision": None})
    return {"status": "added" if not current else "reclassified" if same_bytes else "corrected", "seq": seq, "same_content_as": twins}


def decide_alias(c: Catalog, *, source_key: str, others: list[str], decision: str, reviewer: str, at: str, proposer: str | None = None) -> None:
    """A reviewer decides whether two keys are one source, or splits a name into several. History stays."""
    if decision not in ("same", "distinct", "split") or not isinstance(others, list) or not others or not reviewer or not is_utc(at):
        refuse("alias_decision")
    if proposer is not None and same_identity(reviewer, proposer):
        refuse("alias_self_review")
    if not all(history_of(c, k) for k in (source_key, *others)):
        refuse("alias_unknown_source")
    c["log"].append({
        "type": "alias", "seq": len(c["log"]), "source_key": source_key, "others": sorted(others, key=u16), "decision": decision, "reviewer": reviewer,
        "at": at,
    })


def resolve_key(c: Catalog, key: str) -> dict[str, Any]:
    """Every key that a name now stands for. A split never resolves to one of its parts by guess."""
    decided = [e for e in c["log"] if e["type"] == "alias"]
    split = next((e for e in reversed(decided) if e["source_key"] == key and e["decision"] == "split"), None)
    # The last decision about a pair counts. "distinct" takes an earlier "same" back.
    pairs = {frozenset((e["source_key"], other)): e["decision"] for e in decided if e["decision"] != "split" for other in e["others"]}
    same, grew = {key}, True
    while grew:
        grew = False
        for pair, decision in pairs.items():
            if decision == "same" and pair & same and not pair <= same:
                same |= pair
                grew = True
    joined = max((e["seq"] for e in decided if e["decision"] == "same" and key in (e["source_key"], *e["others"])), default=-1)
    if split and split["seq"] > joined:
        return {"status": "split", "keys": split["others"]}
    return {"status": "resolved", "keys": sorted(same, key=u16)}


def catalog_digest(c: Catalog) -> str:
    return digest(c)
