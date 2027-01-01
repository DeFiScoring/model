"""The state of a dossier at one block, as it was known at one time."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..core.canonical import canonical, u16
from ..core.errors import refuse
from ..core.kit import is_int
from ._values import known, ms, sorted_ids
from .dossier import EVIDENCE_CLASSES, check_dossier, is_dependency, is_single
from .origins import visible_origins

Claim = dict[str, Any]


def roots_of(claims: Mapping[str, Claim], id: str) -> set[str]:
    """The sources of a claim and of everything it was derived from."""
    seen, queue, out = {id}, [id], set()
    while queue:
        c = claims[queue.pop()]
        out.update(c["source_ids"])
        for p in c["derived_from"]:
            if p not in seen:
                seen.add(p)
                queue.append(p)
    return out


def _support(claims: Sequence[Claim], sources: Mapping[str, Any], origins: Mapping[str, str]) -> dict[str, tuple[list[str], str]]:
    """Independent support of each claim: the upstream groups that its evidence ends in, and its weakest evidence class.

    Two sources with one upstream or the same bytes count once. A conclusion needs all its premises, so it is only as
    well supported as the weakest one, and a calculation on a guess stays a guess. Claims in a circle, and what was
    derived from them, never get a value and are missing from the result. A source of their own does not help them,
    because one premise is still unproven.
    """
    support: dict[str, tuple[list[str], str]] = {}
    changed = True
    while changed:
        changed = False
        for c in claims:
            if c["id"] in support or any(p not in support for p in c["derived_from"]):
                continue
            premises = [support[p] for p in c["derived_from"]]
            parts = [groups for groups, _ in premises]
            own = sorted_ids(origins[s] for s in c["source_ids"] if s in sources)
            if own or not parts:
                parts.append(own)
            # min() and max() keep the first of equals, as the legacy reduction does.
            weakest = max((c["evidence_class"], *(w for _, w in premises)), key=EVIDENCE_CLASSES.index)
            support[c["id"]] = min(parts, key=len), weakest
            changed = True
    return support


def as_of(dossier: Any, *, block: int, known_at: str, withdrawn: Iterable[str] = ()) -> dict[str, Any]:
    """withdrawn: IDs of sources or knowledge records that were revoked.

    Anything learned after known_at is not mentioned at all, not even as an exclusion. Otherwise a replay of the past
    would reveal what happened next. A change that was known but not yet in force is listed as scheduled.
    """
    check_dossier(dossier)
    now = ms(known_at)
    if not is_int(block, 0) or now != now:
        refuse("as_of_required", "block and known_at")
    gone = set(withdrawn)
    captured = [s for s in dossier["sources"] if ms(s["captured_at"]) <= now]
    sources = {s["id"]: s for s in captured if s["id"] not in gone and not known(gone, s.get("record_id"))}
    by_id = {c["id"]: c for c in dossier["claims"]}
    record_of = {s["id"]: s.get("record_id") for s in dossier["sources"]}
    learned = [c for c in dossier["claims"] if ms(c["known_at"]) <= now]
    excluded: list[dict[str, Any]] = []

    def basis(c: Claim) -> tuple[list[str], list[str]]:
        ids = sorted_ids(roots_of(by_id, c["id"]))
        return ids, [record_of[s] for s in ids if record_of[s]]

    def drop(c: Claim, reason: str) -> None:
        source_ids, record_ids = basis(c)
        excluded.append({"claim_id": c["id"], "reason": reason, "source_ids": source_ids, "record_ids": record_ids})

    standing = _standing(learned, by_id, sources, block, drop)
    scheduled, current = [], {}
    for c in standing.values():
        start, end = c["effective"]["from_block"], c["effective"]["to_block"]
        if c["withdraws"]:
            continue
        if start > block:
            scheduled.append({"claim_id": c["id"], "from_block": start})
        elif end is not None and end <= block:
            drop(c, "ended")
        elif ms(c["review_expires_at"]) <= now:
            drop(c, "review_expired")
        else:
            current[c["id"]] = c
    # A conclusion holds only while each premise holds, at this block and before its review date.
    changed = True
    while changed:
        changed = False
        for c in list(current.values()):
            if any(p not in current for p in c["derived_from"]):
                del current[c["id"]]
                drop(c, "premise_lost")
                changed = True
    support = _support(list(current.values()), sources, visible_origins(captured, sources))
    claims: list[Claim] = []
    for c in current.values():
        if c["id"] not in support:
            drop(c, "circular")
            continue
        groups, weakest = support[c["id"]]
        source_ids, record_ids = basis(c)
        claims.append({
            **c, "independent_groups": groups, "weakest_class": weakest, "root_source_ids": source_ids, "root_record_ids": record_ids,
            "sources": [_source(sources[s]) for s in c["source_ids"] if s in sources],
        })
    claims.sort(key=lambda c: u16(c["id"]))
    conflicts = _conflicts(claims)
    disputed = {i for x in conflicts for i in x["claim_ids"]}
    for c in claims:
        if c["id"] in disputed:
            c["disputed"] = True
    used = {x for c in claims for x in (c["subject"], c["object"].get("entity"))}
    links = [c for c in claims if "entity" in c["object"]]
    return {
        "schema": "dsi.dossier-view.v1", **{k: dossier[k] for k in ("dossier_id", "protocol_id", "network", "market", "synthetic", "support")},
        "block": block, "known_at": known_at, "entities": [_with_known_address(e, sources) for e in dossier["entities"] if e["id"] in used],
        "claims": claims, "edges": [_edge(c) for c in links if not is_guess(c)],
        # Links without evidence. They are ideas to check and no part of the graph.
        "hypothetical_edges": [_edge(c) for c in links if is_guess(c)],
        "conflicts": conflicts, "scheduled": sorted(scheduled, key=lambda x: u16(x["claim_id"])),
        "excluded": sorted(excluded, key=lambda x: u16(x["claim_id"])),
    }


def _standing(learned: Sequence[Claim], by_id: Mapping[str, Claim], sources: Mapping[str, Any], block: int, drop: Any) -> dict[str, Claim]:
    """A claim stands while a source of its own stands, or every claim it was derived from."""
    replaced = set()
    for c in learned:
        if c["replaces"] is None:
            continue
        old = by_id[c["replaces"]]
        start = c["effective"]["from_block"]
        upcoming = start > block and start > old["effective"]["from_block"] and not c["withdraws"] and canonical(c["object"]) != canonical(old["object"])
        if not upcoming:
            replaced.add(old["id"])
    for c in learned:
        if c["id"] in replaced:
            drop(c, "replaced")
    standing = {c["id"]: c for c in learned if c["id"] not in replaced}
    changed = True
    while changed:
        changed = False
        for c in list(standing.values()):
            lost = bool(c["source_ids"]) and not any(s in sources for s in c["source_ids"])
            if any(p not in standing for p in c["derived_from"]) or (lost and not c["derived_from"]):
                del standing[c["id"]]
                drop(c, "source_withdrawn" if lost else "premise_lost")
                changed = True
    return standing


def _source(s: Mapping[str, Any]) -> dict[str, Any]:
    shown = {k: s[k] for k in ("id", "upstream_group", "revision", "digest", "citation")}
    return {**shown, "record_id": s["record_id"]} if s.get("record_id") else shown


def _conflicts(claims: Iterable[Claim]) -> list[dict[str, Any]]:
    slots: dict[str, list[Claim]] = {}
    for c in claims:
        slot = f"{c['subject']} {c['predicate']}"
        if c["predicate"] in ("parameter", "tokenomics"):
            slot += f" {c['object']['name']}"
        elif not is_single(c["predicate"]):
            continue
        slots.setdefault(slot, []).append(c)
    return [{"slot": slot, "claim_ids": [c["id"] for c in cs]} for slot, cs in slots.items() if len({canonical(c["object"]) for c in cs}) > 1]


def _with_known_address(e: Mapping[str, Any], sources: Mapping[str, Any]) -> Mapping[str, Any]:
    """An address is knowledge too. It is shown only while its source is known and not withdrawn."""
    if "value" in e["address"] and e["address"]["source_id"] not in sources:
        return {**e, "address": {"unknown": "no source for the address at this time"}}
    return e


def is_guess(c: Claim) -> bool:
    return c["weakest_class"] == "hypothesis" or not c["independent_groups"]


def _edge(c: Claim) -> dict[str, Any]:
    kept = ("evidence_class", "weakest_class", "confidence", "independent_groups", "sources", "derived_from")
    edge = {"from": c["subject"], "predicate": c["predicate"], "to": c["object"]["entity"], "claim_id": c["id"], **{k: c[k] for k in kept}}
    return {**edge, "disputed": True} if c.get("disputed") else edge


def dependencies(view: Mapping[str, Any], entity: str) -> list[dict[str, Any]]:
    """Everything a failure could reach `entity` from, with the claims along the way. Incidents are not dependencies."""
    kinds = {e["id"]: e["kind"] for e in view["entities"]}
    below: dict[str, list[Any]] = {}
    for e in view["edges"]:
        if is_dependency(e["predicate"]):
            below.setdefault(e["from"], []).append(e)
    found: dict[str, dict[str, Any]] = {}
    queue: deque[tuple[str, list[str]]] = deque([(entity, [])])
    while queue:
        at, via = queue.popleft()
        for e in below.get(at, ()):
            if e["to"] != entity and e["to"] not in found:
                path = [*via, e["claim_id"]]
                found[e["to"]] = {"entity": e["to"], "kind": kinds[e["to"]], "path": path}
                queue.append((e["to"], path))
    return list(found.values())


def shared_upstreams(view: Mapping[str, Any], oracle: str) -> list[dict[str, Any]]:
    """Feeds of one oracle that end in one upstream group. They fail together, whatever their number."""
    by: dict[str, set[str]] = {}
    for c in view["claims"]:
        if c["subject"] == oracle and c["predicate"] == "reads_from":
            feed = c["object"]["entity"]
            for d in view["claims"]:
                if d["subject"] == feed and d["predicate"] == "relies_on_service":
                    by.setdefault(d["object"]["entity"], set()).add(feed)
    return [{"upstream": upstream, "feeds": sorted_ids(feeds)} for upstream, feeds in by.items() if len(feeds) > 1]


def incidents(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    """An incident is history. Whether it matters now needs its own current evidence, and without that the answer is unknown."""
    return [
        {"incident": c["object"]["entity"], "subject": c["subject"], "claim_id": c["id"], "current_exposure": "unknown"}
        for c in view["claims"] if c["predicate"] == "affected_by"
    ]


def compare_views(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, list[str]]:
    """What changed between two views of one dossier."""
    if a["dossier_id"] != b["dossier_id"]:
        refuse("different_dossiers")
    old, new = ({c["id"]: None for c in v["claims"]} for v in (a, b))
    return {"added": [x for x in new if x not in old], "removed": [x for x in old if x not in new]}
