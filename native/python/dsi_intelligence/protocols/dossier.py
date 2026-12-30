"""Protocol dossier: entities, sources and typed claims about one deployment (dsi.dossier.v1).

A claim has two clocks. `effective` says for which blocks it holds on chain. `known_at` says when we learned it. Claims
are never edited. A correction is a new claim that names the one it replaces.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, NoReturn

from ..core.canonical import digest
from ..core.contracts import problems
from ..core.errors import refuse
from ..core.jsre import js
from ..core.kit import has_exactly, is_digest, is_int, unknown_keys
from ..core.times import is_utc
from ._values import is_id, is_label, is_network, is_scalar, known, ms

ENTITY_KINDS = (
    "contract", "implementation", "governance", "access_control", "oracle", "price_feed", "bridge", "liquidity_venue", "asset", "library",
    "offchain_service", "incident",
)
#: What the evidence is. A judgment or hypothesis never becomes an observation by being repeated.
EVIDENCE_CLASSES = ("observation", "deterministic_calculation", "statistical_estimate", "expert_judgment", "hypothesis")
#: Kinds of position are separate, because a deposit, a borrow, a receipt and a derivative carry different risks.
DOMAINS = ("core", "lending", "borrowing", "staking_receipt", "liquid_staking", "derivative", "tokenomics")
_ENTITY, _VALUE = "entity", "value"
#: predicate -> (object type, whether a failure of the object can reach the subject).
PREDICATES: Mapping[str, tuple[str, bool]] = MappingProxyType({
    **{p: (_ENTITY, True) for p in (
        "implemented_by", "governed_by", "administered_by", "priced_by", "reads_from", "bridged_through", "wraps", "links_library",
        "accepts_collateral", "lends", "traded_on", "relies_on_service",
    )},
    "issues": (_ENTITY, False), "affected_by": (_ENTITY, False),
    **{p: (_VALUE, False) for p in ("release", "parameter", "source_verified", "governance_change", "tokenomics")},
})
# Only one object can hold at a time. Two current ones are a conflict and not a choice.
_SINGLE = frozenset({"implemented_by", "governed_by", "release", "source_verified", "wraps"})
_CONFIDENCE = ("high", "medium", "low")
_ADDRESS = js(r"^0x[0-9a-fA-F]{40}$")
_CLAIM_FIELDS = (
    "id", "domain", "subject", "predicate", "object", "evidence_class", "effective", "known_at", "review_expires_at", "confidence", "source_ids",
    "derived_from", "replaces", "withdraws",
)


def check_address(a: Any, sources: Mapping[str, Any], bad: Callable[[str], NoReturn]) -> None:
    if has_exactly(a, ["unknown"]):
        if not is_label(a["unknown"]):
            bad("address: an unknown needs a reason")
        return
    if has_exactly(a, ["synthetic"]):
        if not is_id(a["synthetic"]):
            bad("address: synthetic reference")
        return
    # An address is copied from a named source. It is never typed from memory or generated.
    good = has_exactly(a, ["value", "source_id"]) and isinstance(a["value"], str) and _ADDRESS.search(a["value"]) and known(sources, a["source_id"])
    if not good:
        bad("address: a value needs its source")


def _bad(what: str) -> NoReturn:
    refuse("dossier_malformed", what)


def check_dossier(d: Any) -> dict[str, Any]:
    """Raises at the first problem. The result is the same object."""
    fields = ["schema", "dossier_id", "protocol_id", "network", "market", "synthetic", "support", "entities", "sources", "claims"]
    if not has_exactly(d, fields) or d["schema"] != "dsi.dossier.v1" or not all(isinstance(d[k], list) for k in ("entities", "sources", "claims")):
        _bad("fields")
    if not all(is_id(d[k]) for k in ("dossier_id", "protocol_id", "market")) or not is_network(d["network"]) or not isinstance(d["synthetic"], bool):
        _bad("identity")
    # Supporting a deployment is a human decision elsewhere. A dossier can only say what it covers.
    support = d["support"]
    if not has_exactly(support, ["status", "reason"]) or support["status"] not in ("research_only", "unsupported") or not is_label(support["reason"]):
        _bad("support")
    sources: dict[str, Any] = {}
    for s in d["sources"]:
        _check_source(s, sources, d["synthetic"])
        sources[s["id"]] = s
    entities: dict[str, Any] = {}
    for e in d["entities"]:
        _check_entity(e, entities, sources, d["synthetic"])
        entities[e["id"]] = e
    claims: dict[str, Any] = {}
    for c in d["claims"]:
        _check_claim(c, claims, entities, sources)
        claims[c["id"]] = c
    for c in claims.values():
        for p in c["derived_from"]:
            if not known(claims, p) or ms(claims[p]["known_at"]) > ms(c["known_at"]):
                _bad(f"claim {c['id']}: derived from a missing or later claim")
        old = c["replaces"]
        if old is not None and not (known(claims, old) and old != c["id"] and ms(claims[old]["known_at"]) < ms(c["known_at"])):
            _bad(f"claim {c['id']}: replaces a missing or later claim")
        if old is not None and (c["subject"], c["predicate"]) != (claims[old]["subject"], claims[old]["predicate"]):
            _bad(f"claim {c['id']}: replaces another claim slot")
    return d


def _check_source(s: Any, sources: Mapping[str, Any], synthetic: bool) -> None:
    fields = ["id", "upstream_group", "revision", "digest", "captured_at", "citation", "record_id"]
    if not isinstance(s, dict) or unknown_keys(s, fields) or not is_id(s.get("id")) or s["id"] in sources:
        _bad("source")
    if not is_id(s.get("upstream_group")) or not is_label(s.get("revision")) or not is_digest(s.get("digest")) or not is_utc(s.get("captured_at")):
        _bad(f"source {s['id']}")
    # A missing citation is a mistake. "None" is a statement, and only a synthetic dossier can make it.
    if "citation" not in s or (s["citation"] is not None and problems("citation", s["citation"])):
        _bad(f"source {s['id']}: citation")
    if not synthetic and s["citation"] is None:
        _bad(f"source {s['id']}: only a synthetic dossier can have a source without a citation")


def _check_entity(e: Any, entities: Mapping[str, Any], sources: Mapping[str, Any], synthetic: bool) -> None:
    if (
        not has_exactly(e, ["id", "kind", "label", "network", "address"]) or not is_id(e["id"]) or e["id"] in entities
        or e["kind"] not in ENTITY_KINDS or not is_label(e["label"])
    ):
        _bad("entity")

    def no(what: str) -> NoReturn:
        _bad(f"entity {e['id']}: {what}")

    check_address(e["address"], sources, no)
    if synthetic and "value" in e["address"]:
        no("a synthetic dossier has no real address")


def _block(n: object) -> bool:
    return is_int(n, 0)


def _check_claim(c: Any, claims: Mapping[str, Any], entities: Mapping[str, Any], sources: Mapping[str, Any]) -> None:
    if not isinstance(c, dict) or not is_id(c.get("id")) or c["id"] in claims:
        _bad("claim id")

    def no(what: str) -> NoReturn:
        _bad(f"claim {c['id']}: {what}")

    if not has_exactly(c, _CLAIM_FIELDS):
        no("fields")
    if (
        c["domain"] not in DOMAINS or not known(entities, c["subject"]) or not known(PREDICATES, c["predicate"])
        or c["evidence_class"] not in EVIDENCE_CLASSES or c["confidence"] not in _CONFIDENCE
    ):
        no("type")
    o = c["object"]
    if PREDICATES[c["predicate"]][0] == _ENTITY:
        good = has_exactly(o, ["entity"]) and known(entities, o["entity"])
    else:
        good = has_exactly(o, ["name", "value"]) and is_label(o["name"]) and is_scalar(o["value"])
    if not good:
        no("object")
    when = c["effective"]
    if (
        not has_exactly(when, ["from_block", "to_block"]) or not _block(when["from_block"])
        or not (when["to_block"] is None or (_block(when["to_block"]) and when["to_block"] > when["from_block"]))
    ):
        no("effective range")
    if not ms(c["review_expires_at"]) > ms(c["known_at"]):
        no("dates")
    ids = c["source_ids"]
    if not isinstance(ids, list) or not all(known(sources, s) for s in ids) or len(set(ids)) != len(ids) or not isinstance(c["derived_from"], list):
        no("provenance")
    # Knowledge cannot be older than the capture it rests on.
    if any(ms(sources[s]["captured_at"]) > ms(c["known_at"]) for s in ids):
        no("known before its source was captured")
    if c["evidence_class"] == "observation" and not ids:
        no("an observation needs a source")
    if c["evidence_class"] not in ("observation", "hypothesis") and not ids and not c["derived_from"]:
        no("no provenance")
    if not isinstance(c["withdraws"], bool) or (c["withdraws"] and c["replaces"] is None):
        no("withdrawal")


def dossier_digest(d: Any) -> str:
    return digest(check_dossier(d))


def is_dependency(predicate: str) -> bool:
    return PREDICATES[predicate][1]


def is_single(predicate: str) -> bool:
    return predicate in _SINGLE
