"""A synthetic graph of two invented protocols on two networks. Networks have real chain IDs, and nothing else is real."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.canonical import sha256

_ONE, _L2 = "eip155:1", "eip155:8453"


def _day(day: int) -> str:
    return f"2026-01-{day:02d}T00:00:00Z"


class _Writer:
    """suffix makes a separate copy, for measurements. Copies share the networks and nothing else."""

    def __init__(self, suffix: str) -> None:
        self.suffix = suffix
        self.sources: list[dict[str, Any]] = []
        self.entities: list[dict[str, Any]] = []
        self.relations: list[dict[str, Any]] = []

    def id(self, x: str) -> str:
        return x if x.startswith("net-") else f"{x}{self.suffix}"

    def name(self, s: str) -> str:
        return f"{s} {self.suffix[1:]}" if self.suffix else s

    def entity(self, id: str, kind: str, label: str, *, network: str | None = None, version: str | None = None, aliases: Sequence[str] = ()) -> None:
        self.entities.append({
            "id": self.id(id), "kind": kind, "label": label if kind == "network" else self.name(label), "aliases": [self.name(a) for a in aliases],
            "network": network, "version": version, "address": {"synthetic": f"synthetic.{self.id(id)}"} if kind in ("contract", "token") else None,
        })

    def source(self, id: str, upstream_group: str, day: int) -> None:
        i = self.id(id)
        self.sources.append({
            "id": i, "upstream_group": self.id(upstream_group), "revision": "rev-1", "digest": sha256(i), "first_known_at": _day(day),
            "citation": None, "record_id": f"doc.{i}",
        })

    def relation(
        self, id: str, subject: str, predicate: str, object: str, sources: Sequence[str] = ("s-docs",), *, start: int = 1, end: int | None = None,
        known: int = 5, status: str = "documented", detail: tuple[str, str] | None = None, replaces: str | None = None,
    ) -> None:
        self.relations.append({
            "id": self.id(f"r-{id}"), "subject": self.id(subject), "predicate": predicate, "object": self.id(object),
            "detail": {"name": detail[0], "value": detail[1]} if detail else None, "evidence_status": status,
            "sources": [{"source_id": self.id(x), "locator": f"section {id}"} for x in sources],
            "effective": {"from": _day(start), "to": _day(end) if end else None}, "known_at": _day(known),
            "review_expires_at": "2026-07-01T00:00:00Z", "replaces": self.id(f"r-{replaces}") if replaces else None, "withdraws": False,
        })


def _entities(w: _Writer) -> None:
    w.entity("net-one", "network", "Ethereum", network=_ONE)
    w.entity("net-l2", "network", "Base", network=_L2)
    w.entity("lend", "protocol", "Example Lend")
    w.entity("lend-v2", "protocol_version", "Example Lend V2", version="2")
    w.entity("lend-v3", "protocol_version", "Example Lend V3", version="3")
    w.entity("swap", "protocol", "Example Swap")
    w.entity("swap-v1", "protocol_version", "Example Swap V1", version="1")
    for x, net, place in (("one", _ONE, "Ethereum"), ("l2", _L2, "Base")):
        w.entity(f"dep-{x}", "deployment", f"Example Lend V3 on {place}", network=net)
        # Two contracts with one name. Only the ID tells them apart.
        w.entity(f"pool-{x}", "contract", "Lend Pool", network=net)
        w.entity(f"impl-{x}-1", "contract", f"Lend Pool implementation 1 {x}", network=net)
        w.entity(f"market-{x}", "lending_market", f"Core market {x}", network=net)
        w.entity(f"oracle-{x}", "oracle", f"Price oracle {x}", network=net)
    w.entity("impl-one-2", "contract", "Lend Pool implementation 2 one", network=_ONE)
    w.entity("feed-a", "price_feed", "Feed A", network=_ONE)
    w.entity("feed-b", "price_feed", "Feed B", network=_ONE)
    w.entity("feed-up", "price_feed", "Upstream feed", network=_ONE)
    w.entity("usd", "token", "Example Dollar", network=_ONE, aliases=["xUSD"])
    w.entity("usd-l2", "token", "Bridged Example Dollar", network=_L2, aliases=["xUSD"])
    w.entity("bridge", "bridge", "Example Bridge")
    w.entity("dao", "governance", "Example DAO")
    w.entity("dep-swap", "deployment", "Example Swap on Ethereum", network=_ONE)
    w.entity("lp", "liquidity_pool", "xUSD pool", network=_ONE)
    w.entity("vault", "vault", "Example Yield Vault", network=_ONE)
    for id_, kind, label in (
        ("gov-upgrade", "governance_action", "Example DAO decision 7"), ("audit-1", "audit", "Example audit 1"), ("audit-2", "audit", "Example audit 2"),
        ("incident", "incident", "Example oracle incident"), ("fix", "correction", "Corrected incident report"),
        ("method-1", "methodology", "Liquidity method 1"), ("method-2", "methodology", "Liquidity method 2"),
    ):
        w.entity(id_, kind, label)


def _sources(w: _Writer) -> None:
    for id_, group, day in (
        ("s-docs", "lend-docs", 2), ("s-mirror", "lend-docs", 3), ("s-chain", "chain", 2), ("s-chain-2", "chain", 16), ("s-gov", "forum", 10),
        ("s-audit", "auditor", 4), ("s-audit-2", "auditor", 20), ("s-incident", "incident-report", 5), ("s-fix", "incident-report", 22),
        ("s-swap", "swap-docs", 3), ("s-method", "method-notes", 6),
    ):
        w.source(id_, group, day)


def _relations(w: _Writer) -> None:
    rel, chain, swap = w.relation, ["s-chain"], ["s-swap"]
    rel("v2", "lend-v2", "version_of", "lend")
    rel("v3", "lend-v3", "version_of", "lend")
    rel("v3-new", "lend-v3", "supersedes", "lend-v2")
    rel("swap-v", "swap-v1", "version_of", "swap", swap)
    rel("gov", "lend", "governed_by", "dao")
    rel("l2", "net-l2", "settles_on", "net-one", chain, status="observed")
    for x in ("one", "l2"):
        rel(f"dep-{x}", f"dep-{x}", "deployment_of", "lend-v3")
        rel(f"on-{x}", f"dep-{x}", "deployed_on", f"net-{x}", ["s-docs", "s-chain"])
        rel(f"pool-{x}", f"pool-{x}", "part_of", f"dep-{x}")
        rel(f"market-{x}", f"market-{x}", "part_of", f"dep-{x}")
        rel(f"runs-{x}", f"market-{x}", "controlled_by_contract", f"pool-{x}")
        rel(f"price-{x}", f"market-{x}", "priced_by", f"oracle-{x}")
        rel(f"impl-{x}", f"pool-{x}", "implemented_by", f"impl-{x}-1", chain, status="observed")
    # The upgrade is announced on day 12 for day 15 and seen on chain on day 16.
    rel("impl-next", "pool-one", "implemented_by", "impl-one-2", ["s-gov"], start=15, known=12)
    rel("impl-one-end", "pool-one", "implemented_by", "impl-one-1", ["s-chain", "s-chain-2"], status="observed", end=15, known=16, replaces="impl-one")
    rel("impl-seen", "pool-one", "implemented_by", "impl-one-2", ["s-chain-2"], status="observed", start=15, known=16, replaces="impl-next")
    rel("reads-a", "oracle-one", "reads_from", "feed-a")
    rel("reads-b", "oracle-one", "reads_from", "feed-b")
    rel("up-a", "feed-a", "reads_from", "feed-up", ["s-docs", "s-mirror"])
    rel("up-b", "feed-b", "reads_from", "feed-up")
    rel("collateral", "market-one", "accepts_collateral", "usd")
    rel("lends", "market-one", "lends", "usd")
    rel("collateral-l2", "market-l2", "accepts_collateral", "usd-l2")
    rel("bridged", "usd-l2", "bridged_through", "bridge")
    rel("bridge-one", "bridge", "connects", "net-one")
    rel("bridge-l2", "bridge", "connects", "net-l2")
    rel("swap-dep", "dep-swap", "deployment_of", "swap-v1", swap)
    rel("swap-on", "dep-swap", "deployed_on", "net-one", swap)
    rel("lp-of", "lp", "part_of", "dep-swap", swap)
    rel("lp-holds", "lp", "holds", "usd", swap)
    rel("vault-market", "vault", "allocates_to", "market-one", swap, status="reported")
    rel("vault-lp", "vault", "allocates_to", "lp", swap, status="reported")
    rel("audit-1", "audit-1", "covers", "impl-one-1", ["s-audit"], detail=("code_revision", "synthetic-1"))
    rel("audit-2", "audit-2", "covers", "impl-one-2", ["s-audit-2"], known=20, start=18)
    rel("audit-new", "audit-2", "supersedes", "audit-1", ["s-audit-2"], known=20, start=18)
    rel("gov-by", "gov-upgrade", "decided_by", "dao", ["s-gov"], known=12)
    rel("gov-what", "gov-upgrade", "changes", "pool-one", ["s-gov"], known=12, start=15, detail=("change", "implementation"))
    rel("incident", "incident", "affected", "oracle-one", ["s-incident"], start=4, status="reported")
    rel("fix", "fix", "corrects", "incident", ["s-fix"], known=22, start=22)
    rel("method", "method-1", "applies_to", "lp", ["s-method"], known=6)
    rel("method-new", "method-2", "supersedes", "method-1", ["s-method"], known=8, start=8)
    rel("guess", "usd", "priced_by", "oracle-l2", [], status="unverified")


def synthetic_graph(suffix: str = "") -> dict[str, Any]:
    w = _Writer(suffix)
    _entities(w)
    _sources(w)
    _relations(w)
    return {
        "schema": "dsi.protocol-graph.v1", "graph_id": f"graph.synthetic{suffix}", "synthetic": True, "sources": w.sources, "entities": w.entities,
        "relations": w.relations,
    }


def scaled_graph(count: int) -> dict[str, Any]:
    """count copies in one graph. They share the networks and nothing else."""
    parts = [synthetic_graph(f"-c{i}" if i else "") for i in range(count)]

    def each_once(field: str) -> list[dict[str, Any]]:
        return list({x["id"]: x for p in parts for x in p[field]}.values())

    relations = [r for i, p in enumerate(parts) for r in p["relations"] if not i or r["predicate"] != "settles_on"]
    return {**parts[0], "graph_id": "graph.scaled", "sources": each_once("sources"), "entities": each_once("entities"), "relations": relations}
