"""Versioned graph over many protocols and networks.

A dossier describes one deployment by block. The graph connects deployments, versions, audits, incidents and methods by
time. Every relation has two clocks: `effective` says when it holds, and `known_at` when we first knew it. Relations are
never edited. A correction is a new relation that names the one it replaces.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, NoReturn

from ..core.canonical import digest
from ..core.contracts import problems
from ..core.errors import refuse
from ..core.kit import has_exactly, is_digest, trim
from ..core.times import is_utc
from ._values import is_id, is_label, is_network, is_scalar, known, ms
from .dossier import check_address

#: kind -> whether an entity of it lives on one network. The same name on two networks is two entities.
KINDS: Mapping[str, bool] = MappingProxyType({
    "network": True, "protocol": False, "protocol_version": False, "deployment": True, "contract": True, "token": True, "oracle": True,
    "price_feed": True, "governance": False, "bridge": False, "lending_market": True, "liquidity_pool": True, "vault": True, "audit": False,
    "incident": False, "correction": False, "methodology": False, "governance_action": False,
})
_VENUE = ("lending_market", "liquidity_pool", "vault")
_PRODUCT = ("protocol", "protocol_version", "deployment", *_VENUE)
_ONCHAIN = ("deployment", "contract", "token", "oracle", "price_feed", "bridge", *_VENUE)
_REPLACEABLE = ("audit", "methodology", "protocol_version")


def _rule(start: Sequence[str], end: Sequence[str], *, single: bool = False, depends: bool = False, structure: bool = False) -> Mapping[str, Any]:
    return MappingProxyType({"from": tuple(start), "to": tuple(end), "single": single, "depends": depends, "structure": structure})


#: single: only one object at a time. depends: a failure of the object can reach the subject. structure: the subject is a part of the object.
PREDICATES: Mapping[str, Mapping[str, Any]] = MappingProxyType({
    "version_of": _rule(["protocol_version"], ["protocol"], single=True, structure=True),
    "deployment_of": _rule(["deployment"], ["protocol_version"], single=True, structure=True),
    "part_of": _rule(["contract", "oracle", *_VENUE], ["deployment"], single=True, structure=True),
    "deployed_on": _rule(["deployment"], ["network"], single=True, depends=True),
    "settles_on": _rule(["network"], ["network"], single=True, depends=True),
    "implemented_by": _rule(["contract"], ["contract"], single=True, depends=True),
    "controlled_by_contract": _rule(["token", "bridge", "oracle", *_VENUE], ["contract"], depends=True),
    "governed_by": _rule(["protocol", "deployment", "contract"], ["governance"], single=True, depends=True),
    "priced_by": _rule(["token", *_VENUE], ["oracle"], depends=True),
    "reads_from": _rule(["oracle", "price_feed"], ["price_feed"], depends=True),
    "accepts_collateral": _rule(["lending_market"], ["token"], depends=True),
    "lends": _rule(["lending_market"], ["token"], depends=True),
    "holds": _rule(["liquidity_pool", "vault"], ["token"], depends=True),
    "allocates_to": _rule(["vault"], _VENUE, depends=True),
    "wraps": _rule(["token"], ["token"], single=True, depends=True),
    "bridged_through": _rule(["token"], ["bridge"], depends=True),
    "connects": _rule(["bridge"], ["network"], depends=True),
    "covers": _rule(["audit"], ["protocol_version", "deployment", "contract"]),
    "affected": _rule(["incident"], [*_PRODUCT, *_ONCHAIN]),
    "corrects": _rule(["correction"], ["incident", "audit", "methodology", *_PRODUCT]),
    "supersedes": _rule(_REPLACEABLE, _REPLACEABLE),
    "decided_by": _rule(["governance_action"], ["governance"], single=True),
    "changes": _rule(["governance_action"], [*_PRODUCT, *_ONCHAIN]),
    "applies_to": _rule(["methodology"], [*_PRODUCT, "token", "network"]),
})
GRAPH_V1 = "dsi.protocol-graph.v1"
GRAPH_V2 = "dsi.protocol-graph.v2"
_KINDS_V2 = MappingProxyType({**KINDS, "service_provider": False})
PREDICATES_V2: Mapping[str, Mapping[str, Any]] = MappingProxyType({
    **PREDICATES,
    "relies_on_service": _rule([*_ONCHAIN, "protocol", "governance", "service_provider"], ["service_provider"], depends=True),
})
#: How we know a relation. `unverified` is an idea to check. It is no part of the graph.
EVIDENCE_STATUS = ("observed", "documented", "reported", "inferred", "unverified")
# A part is on the network of the whole, and a proxy cannot run code of another network.
_ONE_NETWORK = ("deployed_on", "part_of", "implemented_by", "reads_from", "accepts_collateral", "lends", "holds", "wraps")
_RELATION_FIELDS = (
    "id", "subject", "predicate", "object", "detail", "evidence_status", "sources", "effective", "known_at", "review_expires_at", "replaces",
    "withdraws",
)


def _bad(what: str) -> NoReturn:
    refuse("graph_malformed", what)


def _label(s: object) -> bool:
    return is_label(s) and trim(s) != ""  # type: ignore[arg-type]


def check_graph(g: Any) -> dict[str, Any]:
    """Raises at the first problem. The result is the same object."""
    if (
        not has_exactly(g, ["schema", "graph_id", "synthetic", "sources", "entities", "relations"]) or g["schema"] not in (GRAPH_V1, GRAPH_V2)
        or not is_id(g["graph_id"]) or not isinstance(g["synthetic"], bool)
        or not all(isinstance(g[k], list) for k in ("sources", "entities", "relations"))
    ):
        _bad("fields")
    kinds, predicates = (_KINDS_V2, PREDICATES_V2) if g["schema"] == GRAPH_V2 else (KINDS, PREDICATES)
    sources: dict[str, Any] = {}
    for s in g["sources"]:
        _check_source(s, sources, g["synthetic"])
        sources[s["id"]] = s
    entities: dict[str, Any] = {}
    addresses: set[str] = set()
    for e in g["entities"]:
        _check_entity(e, entities, sources, addresses, g["synthetic"], kinds)
        entities[e["id"]] = e
    networks: set[str] = set()
    for e in entities.values():
        if e["kind"] == "network":
            if e["network"] in networks:
                _bad(f"entity {e['id']}: network listed twice")
            networks.add(e["network"])
    relations: dict[str, Any] = {}
    for r in g["relations"]:
        _check_relation(r, relations, entities, sources, predicates)
        relations[r["id"]] = r
    for r in relations.values():
        old = r["replaces"]
        if old is not None and not (known(relations, old) and old != r["id"] and ms(relations[old]["known_at"]) < ms(r["known_at"])):
            _bad(f"relation {r['id']}: replaces a missing or later relation")
        if old is not None and (r["subject"], r["predicate"]) != (relations[old]["subject"], relations[old]["predicate"]):
            _bad(f"relation {r['id']}: replaces another relation slot")
    return g


def _check_source(s: Any, sources: Mapping[str, Any], synthetic: bool) -> None:
    fields = ["id", "upstream_group", "revision", "digest", "first_known_at", "citation", "record_id"]
    if not has_exactly(s, fields) or not is_id(s["id"]) or s["id"] in sources:
        _bad("source")
    if (
        not is_id(s["upstream_group"]) or not _label(s["revision"]) or not is_digest(s["digest"]) or not is_utc(s["first_known_at"])
        or not (s["record_id"] is None or is_id(s["record_id"]))
    ):
        _bad(f"source {s['id']}")
    if not synthetic if s["citation"] is None else problems("citation", s["citation"]):
        _bad(f"source {s['id']}: only a synthetic graph can have a source without a citation")


def _check_entity(
    e: Any, entities: Mapping[str, Any], sources: Mapping[str, Any], addresses: set[str], synthetic: bool, kinds: Mapping[str, bool],
) -> None:
    if (
        not has_exactly(e, ["id", "kind", "label", "aliases", "network", "version", "address"]) or not is_id(e["id"]) or e["id"] in entities
        or not known(kinds, e["kind"]) or not _label(e["label"])
    ):
        _bad("entity")

    def no(what: str) -> NoReturn:
        _bad(f"entity {e['id']}: {what}")

    if not isinstance(e["aliases"], list) or not all(_label(a) for a in e["aliases"]):
        no("aliases")
    if not is_network(e["network"]) if kinds[e["kind"]] else e["network"] is not None:
        no("network")
    if (e["kind"] == "protocol_version") != (e["version"] is not None) or (e["version"] is not None and not _label(e["version"])):
        no("version")
    if e["kind"] not in ("contract", "token"):
        if e["address"] is not None:
            no("only a contract or token has an address")
        return
    check_address(e["address"], sources, no)
    if "value" in e["address"]:
        if synthetic:
            no("a synthetic graph has no real address")
        key = f"{e['network']} {e['kind']} {e['address']['value'].lower()}"
        if key in addresses:
            no("one address is listed as two entities")
        addresses.add(key)


def _check_relation(
    r: Any, relations: Mapping[str, Any], entities: Mapping[str, Any], sources: Mapping[str, Any], predicates: Mapping[str, Mapping[str, Any]],
) -> None:
    if not has_exactly(r, _RELATION_FIELDS) or not is_id(r["id"]) or r["id"] in relations:
        _bad("relation")

    def no(what: str) -> NoReturn:
        _bad(f"relation {r['id']}: {what}")

    if not known(entities, r["subject"]) or not known(entities, r["object"]) or r["subject"] == r["object"] or not known(predicates, r["predicate"]):
        no("type")
    s, o, p = entities[r["subject"]], entities[r["object"]], predicates[r["predicate"]]
    if s["kind"] not in p["from"] or o["kind"] not in p["to"]:
        no("type")
    if r["predicate"] == "supersedes" and s["kind"] != o["kind"]:
        no("only the same kind can be superseded")
    if r["predicate"] in _ONE_NETWORK and s["network"] != o["network"]:
        no("two networks")
    detail, cited = r["detail"], r["sources"]
    if detail is not None and not (has_exactly(detail, ["name", "value"]) and _label(detail["name"]) and is_scalar(detail["value"])):
        no("detail")
    if (
        r["evidence_status"] not in EVIDENCE_STATUS or not isinstance(cited, list)
        or not all(has_exactly(x, ["source_id", "locator"]) and known(sources, x["source_id"]) and _label(x["locator"]) for x in cited)
        or len({x["source_id"] for x in cited}) != len(cited)
    ):
        no("evidence")
    if r["evidence_status"] != "unverified" and not cited:
        no("a relation needs a source and the place in it")
    when = r["effective"]
    if (
        not has_exactly(when, ["from", "to"]) or not is_utc(when["from"])
        or not (when["to"] is None or ms(when["to"]) > ms(when["from"]))
    ):
        no("effective time")
    if not ms(r["review_expires_at"]) > ms(r["known_at"]):
        no("dates")
    if any(ms(sources[x["source_id"]]["first_known_at"]) > ms(r["known_at"]) for x in cited):
        no("known before its source")
    if not isinstance(r["withdraws"], bool) or (r["withdraws"] and r["replaces"] is None):
        no("withdrawal")


def graph_digest(g: Any) -> str:
    return digest(check_graph(g))
