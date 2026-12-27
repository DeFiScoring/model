"""Finds dossiers by exact deployment, answers for one deployment or abstains, and reports invalidation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ..core.canonical import u16
from ..core.errors import refuse
from ._values import known, sorted_ids
from .asof import as_of, is_guess, roots_of
from .dossier import check_dossier

_DEPENDENCY = {
    "priced_by": "oracle", "reads_from": "oracle", "governed_by": "governance", "administered_by": "access_control",
    "bridged_through": "bridge", "traded_on": "liquidity", "links_library": "library",
}


def _abstain(code: str, **extra: Any) -> dict[str, Any]:
    return {"status": "abstained", "code": code, **extra}


def _only_value(claims: list[dict[str, Any]], missing: str, several: str) -> Any:
    """The value when exactly one claim gives it, else why it is unknown."""
    if len(claims) == 1:
        return claims[0]["object"]["value"]
    return {"unknown": several if claims else missing}


class Registry:
    def __init__(self, dossiers: Iterable[Any]) -> None:
        self._all = [check_dossier(d) for d in dossiers]
        self._by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
        for d in self._all:
            key = (d["protocol_id"], d["network"], d["market"])
            if key in self._by_key:
                refuse("duplicate_dossier")
            self._by_key[key] = d

    def find_by_label(self, text: str, *, block: int, known_at: str, withdrawn: Iterable[str] = ()) -> list[dict[str, Any]]:
        """A name is not an identity. It gives the candidates known at this time, and the caller has to choose by ID."""
        gone = tuple(withdrawn)
        return [
            {"dossier_id": d["dossier_id"], "entity_id": e["id"], "network": e["network"], "address": e["address"]}
            for d in self._all for e in as_of(d, block=block, known_at=known_at, withdrawn=gone)["entities"] if e["label"].lower() == text.lower()
        ]

    def _find(self, key: Mapping[str, Any]) -> dict[str, Any] | None:
        return self._by_key.get((key.get("protocol_id"), key.get("network"), key.get("market")))  # type: ignore[arg-type]

    def view(self, key: Mapping[str, Any], *, block: int, known_at: str, withdrawn: Iterable[str] = ()) -> dict[str, Any]:
        """key: {protocol_id, network, market}."""
        d = self._find(key)
        if d is None:
            return _abstain("unsupported_deployment")
        if d["support"]["status"] == "unsupported":
            return _abstain("unsupported_deployment", reason=d["support"]["reason"])
        view = as_of(d, block=block, known_at=known_at, withdrawn=withdrawn)
        return {"status": "ok", "view": view} if view["claims"] else _abstain("no_evidence_at_this_time")

    def deployment(self, key: Mapping[str, Any], entity_id: str, *, block: int, known_at: str, withdrawn: Iterable[str] = ()) -> dict[str, Any]:
        """One contract in the shape that the risk mechanics read. A conflict or a missing fact is never filled in."""
        r = self.view(key, block=block, known_at=known_at, withdrawn=withdrawn)
        if r["status"] != "ok":
            return r
        view = r["view"]
        e = next((x for x in view["entities"] if x["id"] == entity_id), None)
        if e is None:
            return _abstain("unknown_entity")
        if e["network"] != view["network"]:
            return _abstain("entity_on_other_network", network=e["network"])

        def of(subject: str, predicate: str) -> list[dict[str, Any]]:
            return [c for c in view["claims"] if c["subject"] == subject and c["predicate"] == predicate and not is_guess(c)]

        runs = of(entity_id, "implemented_by")
        ids = [c["id"] for c in runs]
        own_guesses = [x for x in view["hypothetical_edges"] if x["from"] == entity_id]
        guesses = [x["claim_id"] for x in own_guesses if x["predicate"] == "implemented_by"]
        if guesses and not runs:
            return _abstain("implementation_without_evidence", claim_ids=guesses)
        if any(c["weakest_class"] not in ("observation", "deterministic_calculation") for c in runs):
            return _abstain("implementation_not_observed", claim_ids=ids)
        if len({c["object"]["entity"] for c in runs}) > 1:
            return _abstain("conflicting_implementation", claim_ids=ids)
        # A claim in a circle was dropped. It may name another implementation, so the rest cannot answer alone.
        claims = {c["id"]: c for c in self._find(key)["claims"]}  # type: ignore[index]
        circular = [x["claim_id"] for x in view["excluded"] if x["reason"] == "circular" and _names_code(claims[x["claim_id"]], entity_id)]
        if circular:
            return _abstain("implementation_in_circle", claim_ids=circular)
        address = e["address"]
        by_id = {c["id"]: c for c in view["claims"]}
        return {
            "status": "ok", "protocol_id": view["protocol_id"], "network": view["network"], "entity_id": entity_id,
            "address": address["value"] if "value" in address else {"unknown": address.get("unknown", "synthetic dossier")},
            "implementation": self._implementation(runs, of),
            "dependencies": [_dependency(x, by_id[x["claim_id"]], of) for x in view["edges"] if x["from"] == entity_id and x["predicate"] in _DEPENDENCY],
            "hypotheses": [x["claim_id"] for x in own_guesses], "conflicts": view["conflicts"], "support": view["support"],
        }

    @staticmethod
    def _implementation(runs: list[dict[str, Any]], of: Any) -> dict[str, Any]:
        if not runs:
            return {"unknown": "no implementation claim"}
        code = runs[0]["object"]["entity"]
        settings = [c for c in of(code, "parameter") if c["object"]["name"] == "compiler_settings_digest"]
        return {
            "id": code, "source_revision": _only_value(of(code, "release"), "no release claim", "conflicting releases"),
            "compiler_settings_digest": _only_value(settings, "no settings claim", "no settings claim"),
            "effective": runs[0]["effective"], "claim_id": runs[0]["id"], "claim_ids": [c["id"] for c in runs],
        }

    def invalidate(
        self, *, cause: str, effective_at: str, known_at: str, source_ids: Iterable[str] = (), record_ids: Iterable[str] = (),
        claim_ids: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        """Claims that lose their basis, with one event for each claim."""
        lost_sources, lost_records, named = set(source_ids), set(record_ids), set(claim_ids)
        hit: dict[str, tuple[list[str], set[str]]] = {}
        for d in self._all:
            claims = {c["id"]: c for c in d["claims"]}
            lost = {s["id"] for s in d["sources"] if s["id"] in lost_sources or known(lost_records, s.get("record_id"))}
            dead = {c["id"] for c in d["claims"] if c["id"] in named or (c["source_ids"] and lost.issuperset(c["source_ids"]))}
            below: dict[str, list[str]] = {}
            for c in d["claims"]:
                for p in c["derived_from"]:
                    below.setdefault(p, []).append(c["id"])
            queue = list(dead)
            while queue:
                fresh = [i for i in below.get(queue.pop(), ()) if i not in dead]
                dead.update(fresh)
                queue += fresh
            for i in dead:
                dossiers, sources = hit.setdefault(i, ([], set()))
                dossiers.append(d["dossier_id"])
                sources |= roots_of(claims, i) & lost
        return [
            {
                "claim_id": i, "cause": cause, "effective_at": effective_at, "known_at": known_at, "affected_dossier_ids": dossiers,
                "source_ids": sorted_ids(sources),
            }
            for i, (dossiers, sources) in sorted(hit.items(), key=lambda x: u16(x[0]))
        ]

    def register(self, impact: Any) -> None:
        """Links every dossier to the knowledge records behind it, so that a revocation reaches it."""
        for d in self._all:
            parents = list(dict.fromkeys(s["record_id"] for s in d["sources"] if s.get("record_id")))
            if parents:
                impact.register(id=f"dossier:{d['dossier_id']}", kind="dossier", parents=parents)


def _names_code(claim: Mapping[str, Any], entity_id: str) -> bool:
    return claim["subject"] == entity_id and claim["predicate"] == "implemented_by"


def _dependency(edge: Mapping[str, Any], claim: Mapping[str, Any], of: Any) -> dict[str, Any]:
    d = {
        "kind": _DEPENDENCY[edge["predicate"]], "target_id": edge["to"],
        "version": _only_value(of(edge["to"], "release"), "no release claim", "no release claim"),
        "effective": claim["effective"], "claim_id": claim["id"], "evidence_class": claim["weakest_class"],
    }
    return {**d, "disputed": True} if claim.get("disputed") else d


def create_registry(dossiers: Iterable[Any]) -> Registry:
    return Registry(dossiers)
