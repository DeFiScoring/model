"""The graph at one time, as it was known at one time, and the questions it answers."""

from __future__ import annotations

import unicodedata
from collections import deque
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from ..core.canonical import u16, u16len
from ..core.errors import refuse
from ..core.jsre import js
from ..core.kit import trim
from ._values import ms, sorted_ids
from .graph import PREDICATES_V2, check_graph, graph_digest
from .origins import visible_origins

Relation = dict[str, Any]
View = dict[str, Any]


def _group(relations: Iterable[Relation], key: Callable[[Relation], str]) -> dict[str, list[Relation]]:
    out: dict[str, list[Relation]] = {}
    for r in relations:
        out.setdefault(key(r), []).append(r)
    return out


def _withdrawn_sources(graph: Mapping[str, Any], withdrawn: Iterable[str]) -> set[str]:
    """Sources that were withdrawn, by their own ID or that of their record, or because they hold the same bytes as one."""
    named = set(withdrawn)
    data = {s["digest"] for s in graph["sources"] if s["id"] in named or s["record_id"] in named}
    return {s["id"] for s in graph["sources"] if s["digest"] in data}


def _edge(r: Relation) -> dict[str, Any]:
    return {"relation_id": r["id"], "subject": r["subject"], "predicate": r["predicate"], "object": r["object"]}


def _shown(r: Relation, sources: Mapping[str, Any], origins: Mapping[str, str]) -> Relation:
    """The relation with what is known about its live sources."""
    live = [x for x in r["sources"] if x["source_id"] in sources]
    about = [{**x, **{k: sources[x["source_id"]][k] for k in ("upstream_group", "revision", "digest", "citation", "record_id")}} for x in live]
    return {**r, "sources": about, "independent_groups": sorted_ids(origins[x["source_id"]] for x in live)}


def as_of_graph(
    graph: Any, *, at: str, known_at: str, withdrawn: Iterable[str] = (), hidden: Iterable[str] = (),
) -> View:
    """withdrawn: IDs of sources or knowledge records that were revoked. A copy with the same bytes falls with them.

    hidden: records that this reader may not see. Their copies are not touched. Nothing learned after known_at appears,
    not even as a reason. A change that was known but is not in force yet is listed under scheduled.
    """
    check_graph(graph)
    time, now = ms(at), ms(known_at)
    if time != time or now != now:
        refuse("as_of_required", "at and known_at")
    gone, unseen = _withdrawn_sources(graph, withdrawn), set(hidden)
    captured = [s for s in graph["sources"] if ms(s["first_known_at"]) <= now]
    sources = {s["id"]: s for s in captured if s["id"] not in gone and s["record_id"] not in unseen}
    origins = visible_origins(captured, sources)
    known = [r for r in graph["relations"] if ms(r["known_at"]) <= now]
    by_id = {r["id"]: r for r in known}
    replaced = set()
    for r in known:
        if r["replaces"] is None:
            continue
        old = by_id[r["replaces"]]
        start = ms(r["effective"]["from"])
        upcoming = start > time and start > ms(old["effective"]["from"]) and not r["withdraws"] and r["object"] != old["object"]
        if not upcoming:
            replaced.add(old["id"])
    current: list[Relation] = []
    hypotheses: list[Relation] = []
    scheduled: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for r in known:
        if r["id"] not in replaced and r["withdraws"]:
            continue
        reason = None
        if r["id"] in replaced:
            reason = "replaced"
        elif r["sources"] and not any(x["source_id"] in sources for x in r["sources"]):
            reason = "source_withdrawn"
        elif ms(r["effective"]["from"]) > time:
            scheduled.append({**_edge(r), "from": r["effective"]["from"]})
            continue
        elif r["effective"]["to"] is not None and ms(r["effective"]["to"]) <= time:
            reason = "ended"
        elif ms(r["review_expires_at"]) <= now:
            reason = "review_expired"
        if reason:
            excluded.append({**_edge(r), "reason": reason, "source_ids": [x["source_id"] for x in r["sources"]]})
        else:
            (hypotheses if r["evidence_status"] == "unverified" else current).append(_shown(r, sources, origins))
    slots = _group((r for r in current if PREDICATES_V2[r["predicate"]]["single"]), lambda r: f"{r['subject']} {r['predicate']}")
    conflicts = [
        {"slot": slot, "relation_ids": sorted_ids(r["id"] for r in rs)} for slot, rs in slots.items() if len({r["object"] for r in rs}) > 1
    ]
    disputed = {i for c in conflicts for i in c["relation_ids"]}
    for r in current:
        if r["id"] in disputed:
            r["disputed"] = True
    # Only entities of a relation that was known by then. An entity alone would already give away what comes next.
    seen = {x for r in (*current, *hypotheses) for x in (r["subject"], r["object"])}
    current.sort(key=lambda r: u16(r["id"]))
    return {
        "schema": "dsi.graph-view.v1", "graph_id": graph["graph_id"], "synthetic": graph["synthetic"], "at": at, "known_at": known_at,
        "entities": {e["id"]: _with_known_address(e, sources) for e in graph["entities"] if e["id"] in seen}, "relations": current,
        "hypotheses": sorted(hypotheses, key=lambda r: u16(r["id"])), "conflicts": sorted(conflicts, key=lambda c: u16(c["slot"])),
        "scheduled": sorted(scheduled, key=lambda x: u16(x["relation_id"])), "excluded": sorted(excluded, key=lambda x: u16(x["relation_id"])),
        "from": _group(current, lambda r: r["subject"]), "to": _group(current, lambda r: r["object"]),
    }


def _with_known_address(e: Mapping[str, Any], sources: Mapping[str, Any]) -> Mapping[str, Any]:
    a = e["address"]
    if a and "value" in a and a["source_id"] not in sources:
        return {**e, "address": {"unknown": "no source for the address at this time"}}
    return e


def _abstain(code: str) -> dict[str, Any]:
    return {"status": "abstained", "code": code}


# One place of a walk: an entity, and whether it was reached as the whole of something.
State = tuple[str, bool]
Step = tuple[Relation, State]


def _walk(
    view: View, starts: list[State], steps: Callable[[str, bool], Iterable[Step]], listed: Callable[[State], bool] = lambda _: True,
) -> list[dict[str, Any]]:
    """A breadth-first walk.

    An entity depends on its parts and on what the whole depends on, for example the network of its deployment. It does
    not depend on the other parts of that whole. So the walk does not go down again from an entity that it reached as a
    whole.
    """
    seen, origin = set(starts), starts[0][0]
    queue = deque((s, (), False) for s in starts)
    found: dict[str, dict[str, Any]] = {}
    while queue:
        state, path, disputed = queue.popleft()
        for r, to in steps(*state):
            if to in seen:
                continue
            seen.add(to)
            way, doubt = (*path, r["id"]), disputed or r.get("disputed") is True
            queue.append((to, way, doubt))
            if to[0] != origin and to[0] not in found and listed(to):
                found[to[0]] = {"entity": to[0], "kind": view["entities"][to[0]]["kind"], "path": list(way), "disputed": doubt}
    return list(found.values())


def _out(view: View, entity: str, rule: str) -> list[Relation]:
    return [r for r in view["from"].get(entity, ()) if PREDICATES_V2[r["predicate"]][rule]]


def _into(view: View, entity: str, rule: str) -> list[Relation]:
    return [r for r in view["to"].get(entity, ()) if PREDICATES_V2[r["predicate"]][rule]]


def _of(view: View, entity: str, predicate: str) -> list[Relation]:
    """Relations of this kind that point to the entity."""
    return [r for r in view["to"].get(entity, ()) if r["predicate"] == predicate]


def dependency_steps(view: View, entity: str, whole: bool) -> Iterable[Step]:
    """The same direction and part/whole rules for ranked and evidence-backed walks."""
    outgoing = view["from"].get(entity, ())
    for r in outgoing:
        if PREDICATES_V2[r["predicate"]]["depends"]:
            yield r, (r["object"], False)
    for r in outgoing:
        if PREDICATES_V2[r["predicate"]]["structure"]:
            yield r, (r["object"], True)
    if not whole:
        for r in view["to"].get(entity, ()):
            if PREDICATES_V2[r["predicate"]]["structure"]:
                yield r, (r["subject"], False)


def dependencies_of(view: View, id: str) -> dict[str, Any]:
    """Everything whose failure can reach this entity, with the relations along the way."""
    if id not in view["entities"]:
        return _abstain("unknown_entity")
    return {"status": "ok", "dependencies": _walk(view, [(id, False)], lambda x, whole: dependency_steps(view, x, whole))}


def dependents_of(view: View, id: str) -> dict[str, Any]:
    """Everything that a failure of this entity can reach. It is the same walk backwards."""
    if id not in view["entities"]:
        return _abstain("unknown_entity")

    def steps(x: str, whole: bool) -> Iterable[Step]:
        for r in _into(view, x, "structure" if whole else "depends"):
            yield r, (r["subject"], False)
            yield r, (r["subject"], True)
        if not whole:
            yield from ((r, (r["object"], False)) for r in _out(view, x, "structure"))

    return {"status": "ok", "dependents": _walk(view, [(id, False), (id, True)], steps, lambda to: not to[1])}


def parts_of(view: View, id: str) -> list[str]:
    """The entity and all its parts: versions, deployments, contracts, markets."""

    def steps(x: str, _whole: bool) -> Iterable[Step]:
        return ((r, (r["subject"], False)) for r in _into(view, x, "structure"))

    return [id, *(x["entity"] for x in _walk(view, [(id, False)], steps))]


_NO_WORD = js(r"[^\p{L}\p{N}]+", "u")


def _plain(s: str) -> str:
    return trim(_NO_WORD.sub(" ", unicodedata.normalize("NFKC", s).lower()))


def find_entities(view: View, text: str) -> list[dict[str, Any]]:
    """Every entity with this ID, name, alias or address. A name can fit several, and then the caller has to choose by ID."""
    want = _plain(text)

    def fits(e: Mapping[str, Any]) -> bool:
        a = e["address"]
        by_address = bool(a) and "value" in a and a["value"].lower() == text.lower()
        return e["id"] == text or by_address or any(_plain(n) == want for n in (e["label"], *e["aliases"]))

    hits = [{k: e[k] for k in ("id", "kind", "label", "network", "version")} for e in view["entities"].values() if fits(e)]
    return sorted(hits, key=lambda h: u16(h["id"]))


def audit_scope(view: View, contract: str) -> dict[str, Any]:
    """Do the audits that we know of cover the code that runs now?

    An audit of an earlier implementation says nothing about the current one. "covered" means only that an audit names
    this code. It is no statement about its safety.
    """
    c = view["entities"].get(contract)
    if c is None or c["kind"] != "contract":
        return _abstain("not_a_contract" if c else "unknown_entity")
    # A proxy can point to a proxy. The code that runs is at the end of the chain.
    chain: list[str] = []
    old: list[str] = []
    code = contract
    while True:
        runs = [r for r in view["from"].get(code, ()) if r["predicate"] == "implemented_by"]
        past = [x for x in (*view["excluded"], *view["hypotheses"]) if x["predicate"] == "implemented_by" and x["subject"] == code]
        if any(r.get("disputed") for r in runs):
            return _abstain("conflicting_implementation")
        if not runs:
            if past:
                # It was a proxy, and nobody knows what it runs now. An audit of the proxy itself does not answer that.
                return _abstain("implementation_unknown")
            break
        old += [x["object"] for x in past if x.get("reason") == "ended"]
        chain.append(code)
        code = runs[0]["object"]
        if code in chain:
            return _abstain("implementation_unknown")

    def audits_of(entities: Iterable[str], scope: str) -> list[dict[str, Any]]:
        return [
            {"audit": r["subject"], "relation_id": r["id"], "scope": scope, "superseded": bool(_of(view, r["subject"], "supersedes"))}
            for x in entities for r in _of(view, x, "covers")
        ]

    earlier = [x for x in dict.fromkeys(old) if x != code and x not in chain]
    audits = audits_of([code], "current_code") + audits_of(chain, "proxy_only") + audits_of(earlier, "earlier_code")
    if any(a["scope"] == "current_code" and not a["superseded"] for a in audits):
        coverage = "covered"
    else:
        coverage = "outdated" if any(a["scope"] != "proxy_only" for a in audits) else "unknown"
    return {"status": "ok", "contract": contract, "code": code, "audits": audits, "coverage": coverage}


def incident_history(view: View, id: str) -> dict[str, Any]:
    """Incidents are history, and a correction changes what an incident report means. Current exposure needs its own evidence."""
    if id not in view["entities"]:
        return _abstain("unknown_entity")
    return {"status": "ok", "incidents": [
        {
            "incident": r["subject"], "relation_id": r["id"], "corrections": [x["subject"] for x in _of(view, r["subject"], "corrects")],
            "current_exposure": "unknown",
        }
        for r in _of(view, id, "affected")
    ]}


def support_for(view: View, *, subject: str, predicate: str, object: str) -> dict[str, Any]:
    """How many independent origins state this. Several relations can say the same, and their origins are counted once.

    "corroborated" needs two origins. It is an upper limit, because a copy that nobody recorded as one still counts.
    """
    same = [r for r in view["relations"] if (r["subject"], r["predicate"], r["object"]) == (subject, predicate, object)]
    if not same:
        return _abstain("not_stated")
    origins = sorted_ids(g for r in same for g in r["independent_groups"])
    return {
        "status": "ok", "relation_ids": [r["id"] for r in same], "sources": len({s["source_id"] for r in same for s in r["sources"]}),
        "origins": origins, "support": "corroborated" if len(origins) > 1 else "single_origin",
        "disputed": any(r.get("disputed") is True for r in same),
    }


def shared_dependencies(view: View, wanted: Iterable[str]) -> dict[str, Any]:
    """What several entities have in common below them: a bridge, an oracle, a token or a contract that can reach all of them."""
    ids = list(dict.fromkeys(wanted))
    each = [dependencies_of(view, i) for i in ids]
    bad = next((x for x in each if x["status"] != "ok"), None)
    if bad or len(ids) < 2:
        return bad or _abstain("two_entities_needed")
    by: dict[str, list[dict[str, Any]]] = {}
    for i, x in zip(ids, each, strict=True):
        for d in x["dependencies"]:
            by.setdefault(d["entity"], []).append({"of": i, "path": d["path"]})
    shared = sorted(((e, v) for e, v in by.items() if len(v) > 1), key=lambda x: (-len(x[1]), u16(x[0])))
    return {"status": "ok", "shared": [{"entity": e, "kind": view["entities"][e]["kind"], "reaches": v} for e, v in shared]}


def timeline_of(graph: Any, *, subject: str, predicate: str, known_at: str, withdrawn: Iterable[str] = ()) -> dict[str, Any]:
    """Every value that one slot had, by effective time, as it was known at known_at.

    For contract versions, governance or prices over time. A relation that was replaced or that lost its sources is left
    out, because it is no history.
    """
    if predicate not in PREDICATES_V2:
        refuse("unknown_predicate")
    v = as_of_graph(graph, at=known_at, known_at=known_at, withdrawn=withdrawn)
    state = {r["id"]: "current" for r in v["relations"]} | {r["id"]: "hypothesis" for r in v["hypotheses"]}
    state |= {x["relation_id"]: x["reason"] for x in v["excluded"] if x["reason"] in ("ended", "review_expired")}
    state |= {x["relation_id"]: "scheduled" for x in v["scheduled"]}
    steps = [r for r in graph["relations"] if r["id"] in state and r["subject"] == subject and r["predicate"] == predicate]
    if not steps:
        return _abstain("not_stated")
    steps.sort(key=lambda r: (ms(r["effective"]["from"]), u16(r["id"])))
    return {"status": "ok", "steps": [
        {
            "relation_id": r["id"], "object": r["object"], **r["effective"], "known_at": r["known_at"], "evidence_status": r["evidence_status"],
            "state": state[r["id"]],
        }
        for r in steps
    ]}


def invalidated(graph: Mapping[str, Any], *, withdrawn: Iterable[str], cause: str, at: str) -> list[dict[str, Any]]:
    """Relations that lose every source, in the form that the research gaps read."""
    dead = _withdrawn_sources(graph, withdrawn)
    return [
        {"relation_id": r["id"], "subject": r["subject"], "cause": cause, "at": at, "source_ids": sorted_ids(x["source_id"] for x in r["sources"])}
        for r in graph["relations"] if r["sources"] and all(x["source_id"] in dead for x in r["sources"])
    ]


class GraphEntities:
    """Entity port for retrieval.

    It finds the entities that a question names and the released records that carry evidence about them or their parts.
    The time of the question is used for both clocks. available: IDs of the records that the reader may see. An entity
    that only other records mention is not named.
    """

    def __init__(self, graph: Any, withdrawn: Callable[[], Iterable[str]]) -> None:
        self._graph, self._withdrawn, self._base = graph, withdrawn, graph_digest(graph)
        self._linked = list(dict.fromkeys(s["record_id"] for s in graph["sources"] if s["record_id"]))
        self._views: dict[Any, View] = {}

    def state(self) -> list[Any]:
        return [self._base, sorted(self._withdrawn(), key=u16)]

    def _view(self, as_of: str, available: Collection[str] | None) -> View:
        gone = tuple(sorted(self._withdrawn(), key=u16))
        hidden = () if available is None else tuple(i for i in self._linked if i not in available)
        key = (as_of, gone, hidden)
        if key not in self._views:
            if len(self._views) > 32:
                self._views.clear()
            self._views[key] = as_of_graph(self._graph, at=as_of, known_at=as_of, withdrawn=gone, hidden=hidden)
        return self._views[key]

    @staticmethod
    def _records(view: View, id: str) -> set[str]:
        relations = (r for x in parts_of(view, id) for side in ("from", "to") for r in view[side].get(x, ()))
        return {s["record_id"] for r in relations for s in r["sources"] if s["record_id"]}

    def records(self, id: str, as_of: str, available: Collection[str] | None = None) -> list[str] | None:
        """None when the entity was not known at this time."""
        v = self._view(as_of, available)
        return sorted_ids(self._records(v, id)) if id in v["entities"] else None

    def match(self, query: str, as_of: str, available: Collection[str] | None = None) -> dict[str, list[str]]:
        v, text = self._view(as_of, available), f" {_plain(query)} "
        names: dict[str, list[str]] = {}
        for e in v["entities"].values():
            for n in dict.fromkeys(_plain(x) for x in (e["label"], *e["aliases"])):
                if u16len(n) > 2 and f" {n} " in text:
                    names.setdefault(n, []).append(e["id"])
        # "Example Lend V3" also contains "Example Lend". The longer name is what the question means.
        longest = {n: ids for n, ids in names.items() if not any(m != n and f" {n} " in f" {m} " for m in names)}
        ids = sorted_ids(i for found in longest.values() for i in found)
        records: set[str] = set().union(*(self._records(v, i) for i in ids))
        return {"entities": ids, "ambiguous": sorted_ids(n for n, found in longest.items() if len(found) > 1), "records": sorted_ids(records)}


def graph_entities(graph: Any, *, withdrawn: Callable[[], Iterable[str]] = lambda: ()) -> GraphEntities:
    """withdrawn() gives the revoked records at every question, so that a revocation is followed at once."""
    return GraphEntities(graph, withdrawn)
