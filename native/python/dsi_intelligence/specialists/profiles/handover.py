"""Turns the result of one tool into the evidence for the next one, with its doubt (#270).

A risk figure over a replayed balance is only as sure as the block under that balance. The Rust program refuses evidence that is
too old or not final, but it believes the record that the host writes. This module writes the record from the receipt, so a host
cannot forget the doubt on the way. It fails closed: an incomplete result feeds no further calculation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.times import iso, utc_ms
from ...domain_tools.calls import Evidence
from ...domain_tools.client import RECEIPT as NATIVE_RECEIPT
from .marks import nature
from .tools import not_final

Json = dict[str, Any]


def _event_ms(receipt: Mapping[str, Any], rows: list[Json]) -> int:
    """The oldest event under the result. A price is as old as its round, however recently somebody read it."""
    oldest = min(utc_ms(r["observed_at"]) or 0 for r in rows)
    if not receipt["method"].startswith("oracle."):
        return oldest
    age = receipt["output"].get("age")
    if isinstance(age, bool) or not isinstance(age, int) or age < 0:
        fail("refused", "upstream_age_unknown")
    return min(oldest, (utc_ms(receipt["origin"]["as_of"]) or 0) - age * 1000)


def _place(receipt: Mapping[str, Any], rows: list[Json]) -> Json:
    """The block that the result rests on, and whether it is final. One block that is not final makes the whole result so."""
    held = [r for r in rows if r["block"] is not None]
    hashes: dict[int, str] = {}
    for row in held:
        height, block_hash = row["block"]["position"], row["block"]["hash"]
        if hashes.setdefault(height, block_hash) != block_hash:
            fail("refused", "upstream_blocks_conflict")
    block = max((r["block"] for r in held), key=lambda b: b["position"], default=None)
    replay_unfinalized = False
    if receipt["method"] == "chain.replay":
        block = (receipt["output"].get("projection") or {}).get("tip") or fail("refused", "upstream_block_unknown")
        finalized = receipt["output"].get("finalized") or {}
        replay_unfinalized = any(block[k] != finalized.get(k) for k in ("position", "hash"))
    if block is None:
        return {}
    # not_final() looks at the blocks of the input too.
    finality = "unknown" if any(r["finality"] == "unknown" for r in held) else "not_final" if replay_unfinalized or not_final(receipt) else "final"
    return {"position": block["position"], "block_hash": block["hash"], "finality": finality}


def handover(receipt: Mapping[str, Any]) -> Evidence:
    """The evidence record of a result, for a later question. receipt: a tool receipt that check_receipt() has passed.

    A simulated or an estimated result can only be an assumption of the next calculation, which makes that one a scenario too.
    """
    if receipt["status"] != "ok":
        fail("refused", "upstream_result_incomplete")
    if receipt["output_digest"] != digest(receipt["output"]):
        fail("drift", "upstream_output_changed")
    origin = receipt["origin"]
    if origin is None or not origin.get("evidence"):
        fail("refused", "upstream_result_without_origin")
    if origin.get("state") in ("partial", "abstained"):
        fail("refused", "upstream_result_incomplete")
    engine, method = receipt.get("engine"), origin.get("method")
    if (
        not isinstance(engine, Mapping) or not isinstance(method, Mapping)
        or origin.get("schema") != NATIVE_RECEIPT or origin.get("state") != "calculated" or origin.get("reason") is not None
        or method.get("id") != receipt["method"] or origin.get("result_digest") != receipt["output_digest"]
        or origin.get("basis") != receipt["basis"]
        or origin.get("tool") != {"name": engine.get("name"), "version": engine.get("version"), "digest": engine.get("build_digest")}
    ):
        fail("drift", "upstream_receipt_mismatch")
    rows = origin["evidence"]
    cutoff = utc_ms(origin["as_of"])
    if cutoff is None or any(utc_ms(r[k]) is None for r in rows for k in ("observed_at", "known_at")):
        fail("drift", "upstream_result_malformed")
    chains = {r["chain_id"] for r in rows if r["chain_id"] is not None}
    if len(chains) > 1:
        fail("refused", "upstream_result_of_several_chains")
    name = digest(receipt)
    times = {"observed_at": iso(_event_ms(receipt, rows)), "known_at": iso(max(cutoff, *(utc_ms(r["known_at"]) or 0 for r in rows)))}
    chain = next(iter(chains), None)
    if receipt["basis"] == "scenario" or nature(receipt["method"]) != "calculated":
        return Evidence(id=f"result.{name[:24]}", digest=name, basis="assumed", chain_id=chain, **times)
    return Evidence(id=f"result.{name[:24]}", digest=name, chain_id=chain, **times, **_place(receipt, rows))


@dataclass(frozen=True, slots=True)
class FieldLink:
    """One host-selected Rust output field and the input slot that receives its exact value."""

    receipt: Mapping[str, Any]
    output: tuple[str | int, ...]
    input: tuple[str | int, ...]


def _at(value: Any, path: tuple[str | int, ...]) -> Any:
    try:
        for key in path:
            if isinstance(value, Mapping) and isinstance(key, str):
                value = value[key]
            elif isinstance(value, list) and type(key) is int and key >= 0:
                value = value[key]
            else:
                fail("refused", "upstream_field_missing")
        return value
    except (KeyError, IndexError, TypeError):
        fail("refused", "upstream_field_missing")


def bind_inputs(inputs: Mapping[str, Any], links: Sequence[FieldLink]) -> list[Evidence]:
    """Verify the copied values before admitting the upstream receipts to the downstream question."""
    evidence: dict[str, Evidence] = {}
    paths: dict[str, list[Json]] = {}
    targets = set()
    for link in links:
        if not link.output or not link.input or link.input in targets:
            fail("refused", "upstream_field_ambiguous")
        targets.add(link.input)
        item = handover(link.receipt)
        upstream, downstream = _at(link.receipt["output"], link.output), _at(inputs, link.input)
        if isinstance(upstream, (Mapping, list, tuple)) or upstream is None or type(upstream) is not type(downstream) or upstream != downstream:
            fail("refused", "upstream_field_mismatch")
        evidence[item.digest] = item
        paths.setdefault(item.digest, []).append({"output": list(link.output), "input": list(link.input), "value_digest": digest(upstream)})
    bound = []
    for source, item in sorted(evidence.items()):
        identity = digest({"upstream_receipt": source, "links": sorted(paths[source], key=digest)})
        bound.append(replace(item, id=f"result.{identity[:24]}", digest=identity))
    return bound



def corroborate_replay(providers: Mapping[str, Any], replay: Mapping[str, Any]) -> Evidence:
    """Bind provider comparison evidence to the exact block and cutoff of a checked chain replay."""
    if (providers["method"], replay["method"]) != ("chain.providers", "chain.replay"):
        fail("refused", "provider_agreement_wrong_methods")
    item, frontier = handover(providers), handover(replay)
    agreement = providers["output"].get("agreed_to") or {}
    if (
        item.basis != "observed" or frontier.basis != "observed" or item.chain_id is None or item.chain_id != frontier.chain_id
        or providers["origin"]["as_of"] != replay["origin"]["as_of"]
        or frontier.position is None or frontier.block_hash is None
        or (agreement.get("position"), agreement.get("hash")) != (frontier.position, frontier.block_hash)
    ):
        fail("refused", "provider_agreement_off_replay")
    identity = digest({"providers": item.digest, "replay": frontier.digest})
    return replace(item, id=f"result.{identity[:24]}", digest=identity)
