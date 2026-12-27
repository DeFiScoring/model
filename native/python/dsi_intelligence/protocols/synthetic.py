"""A synthetic dossier shaped like the Ethereum Aave V3 Core market.

The structure is realistic. Every block number, date, reference and incident is invented, and there is no address. It
says nothing about the real deployment.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.canonical import sha256

_NETWORK = "eip155:1"
_ENTITIES = (
    ("pool", "contract", "Pool"), ("pool-etherfi", "contract", "Pool"), ("pool-impl-1", "implementation", "Pool implementation 1"),
    ("pool-impl-2", "implementation", "Pool implementation 2"), ("governance", "governance", "Governance executor"),
    ("acl", "access_control", "Access control manager"), ("emergency", "access_control", "Emergency admin"), ("oracle", "oracle", "Price oracle"),
    ("feed-eth", "price_feed", "ETH price feed"), ("feed-steth", "price_feed", "Staked ETH price feed"),
    ("feed-provider", "offchain_service", "Feed provider"), ("weth", "asset", "Wrapped ether"), ("wsteth", "asset", "Wrapped staked ether"),
    ("steth", "asset", "Staked ether"), ("bridged", "asset", "Bridged token"), ("bridge", "bridge", "Example bridge"),
    ("atoken", "asset", "Interest-bearing deposit receipt"), ("dex", "liquidity_venue", "Example exchange pool"),
    ("logic", "library", "Liquidation logic library"), ("incident-1", "incident", "Synthetic oracle incident"),
)
_SOURCES = (
    ("src-chain-a", "chain", 2), ("src-docs", "protocol-docs", 2), ("src-mirror", "protocol-docs", 3), ("src-gov", "governance-forum", 10),
    ("src-chain-b", "chain", 15), ("src-feed", "feed-docs", 2), ("src-incident", "incident-report", 4),
)


def _day(day: int) -> str:
    return f"2026-01-{day:02d}T00:00:00Z"


class _Claims:
    def __init__(self) -> None:
        self.all: list[dict[str, Any]] = []

    def add(
        self, id: str, subject: str, predicate: str, object: str | tuple[str, Any], *, domain: str = "core", start: int = 100, end: int | None = None,
        known: int = 5, sources: Sequence[str] = ("src-chain-a",), evidence: str = "observation", confidence: str = "medium",
        derived: Sequence[str] = (), replaces: str | None = None,
    ) -> None:
        """object: the ID of an entity, or (name, value)."""
        self.all.append({
            "id": f"claim.{id}", "domain": domain, "subject": subject, "predicate": predicate,
            "object": {"entity": object} if isinstance(object, str) else {"name": object[0], "value": object[1]}, "evidence_class": evidence,
            "effective": {"from_block": start, "to_block": end}, "known_at": _day(known), "review_expires_at": "2026-07-01T00:00:00Z",
            "confidence": confidence, "source_ids": list(sources), "derived_from": [f"claim.{x}" for x in derived],
            "replaces": f"claim.{replaces}" if replaces else None, "withdraws": False,
        })


def _claims() -> list[dict[str, Any]]:
    c = _Claims()
    claim, copies, chain = c.add, ["src-docs", "src-mirror"], ["src-chain-b"]
    claim("impl-1", "pool", "implemented_by", "pool-impl-1")
    # The upgrade was announced on day 12 and seen on chain on day 16. The open range of the first claim is corrected then.
    claim("upgrade-proposal", "pool", "governance_change", ("implementation", "pool-impl-2"), start=200, known=12, sources=["src-gov"])
    claim("impl-1-ended", "pool", "implemented_by", "pool-impl-1", end=200, known=16, sources=["src-chain-a", "src-chain-b"], replaces="impl-1")
    claim("impl-2", "pool", "implemented_by", "pool-impl-2", start=200, known=16, sources=chain)
    claim("impl-1-release", "pool-impl-1", "release", ("release", "synthetic-3.0"), sources=copies)
    claim("impl-2-release", "pool-impl-2", "release", ("release", "synthetic-3.1"), start=200, known=16, sources=chain)
    claim("impl-1-verified", "pool-impl-1", "source_verified", ("source_verified", True))
    claim("etherfi-impl", "pool-etherfi", "implemented_by", "pool-impl-1")
    claim("governed", "pool", "governed_by", "governance")
    claim("admin", "pool", "administered_by", "acl")
    claim("emergency", "pool", "administered_by", "emergency")
    claim("library", "pool", "links_library", "logic")
    claim("priced", "pool", "priced_by", "oracle")
    claim("reads-eth", "oracle", "reads_from", "feed-eth")
    claim("reads-steth", "oracle", "reads_from", "feed-steth")
    claim("feed-eth-provider", "feed-eth", "relies_on_service", "feed-provider", sources=["src-feed"])
    claim("feed-steth-provider", "feed-steth", "relies_on_service", "feed-provider", sources=["src-feed"])
    claim("collateral-weth", "pool", "accepts_collateral", "weth", domain="lending")
    claim("collateral-wsteth", "pool", "accepts_collateral", "wsteth", domain="lending")
    claim("collateral-bridged", "pool", "accepts_collateral", "bridged", domain="lending")
    claim("borrow-weth", "pool", "lends", "weth", domain="borrowing")
    claim("receipt", "pool", "issues", "atoken", domain="lending")
    claim("wsteth-wraps", "wsteth", "wraps", "steth", domain="liquid_staking")
    claim("bridged-via", "bridged", "bridged_through", "bridge")
    claim("liquidity", "wsteth", "traded_on", "dex", domain="liquid_staking")
    claim("threshold", "wsteth", "parameter", ("liquidation_threshold_bps", 6000), domain="lending", sources=copies)
    claim("incident", "oracle", "affected_by", "incident-1", sources=["src-incident"], start=120)
    claim(
        "shared-feed-risk", "oracle", "parameter", ("independent_feeds", 1), evidence="deterministic_calculation", sources=[],
        derived=["feed-eth-provider", "feed-steth-provider"], known=6,
    )
    claim("bridge-view", "bridged", "parameter", ("bridge_risk", "elevated"), evidence="expert_judgment", sources=["src-docs"], confidence="low")
    return c.all


def synthetic_aave_v3_core() -> dict[str, Any]:
    return {
        "schema": "dsi.dossier.v1", "dossier_id": "dossier.synthetic-aave-v3-core", "protocol_id": "aave-v3", "network": _NETWORK, "market": "core",
        "synthetic": True, "support": {"status": "research_only", "reason": "synthetic data"},
        "entities": [
            {"id": i, "kind": kind, "label": label, "network": _NETWORK, "address": {"synthetic": f"synthetic.{i}"}} for i, kind, label in _ENTITIES
        ],
        "sources": [
            {
                "id": i, "upstream_group": group, "revision": "rev-1", "digest": sha256(i), "captured_at": _day(day), "citation": None,
                "record_id": f"doc.{i}",
            }
            for i, group, day in _SOURCES
        ],
        "claims": _claims(),
    }
