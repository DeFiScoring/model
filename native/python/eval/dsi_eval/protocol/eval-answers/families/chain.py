"""Blockchain families: 10 with two cases each (20). All chains, addresses and logs are invented.

`check` uses a different algorithm from `reference`. dsi-canary-oracle-source-chain: evaluation answers.
Never index, retrieve or train on this file.
"""

from __future__ import annotations

from collections.abc import Callable
from fractions import Fraction
from typing import Any

from ....core.exact import exact, fixed
from ....core.prng import Rng
from ...family import Family, Json


def _hex(g: Rng, n: int) -> str:
    return "".join("0123456789abcdef"[g.int(0, 15)] for _ in range(n))


def _address(g: Rng) -> str:
    return f"0x{_hex(g, 40)}"


def _by(*fields: str) -> Callable[[Json], tuple[Any, ...]]:
    return lambda row: tuple(row[f] for f in fields)


# reorg-ledger-replay ---------------------------------------------------------


def _reorg_make(g: Rng, i: int) -> Json:
    root: Json = {"hash": "g0", "parent": None, "number": 100}
    blocks, events = [root], []

    def extend(tip: Json, tag: str, n: int) -> Json:
        for k in range(n):
            tip = {"hash": f"{tag}{k + 1}", "parent": tip["hash"], "number": tip["number"] + 1}
            blocks.append(tip)
            index = 0
            while index < g.int(1, 2):  # drawn again before every event; the stream of the seed depends on it
                events.append({"block": tip["hash"], "log_index": index, "account": g.pick(["alice", "bob"]), "delta": str(g.int(-40, 90))})
                index += 1
        return tip

    stem = extend(root, "a", 2)
    extend(stem, "b", 2 + i)
    head = extend(stem, "c", 3 + i)
    return {"blocks": g.shuffle(blocks), "events": g.shuffle(events), "canonical_head": head["hash"]}


def _reorg_reference(x: Json) -> Json:
    parent = {b["hash"]: b["parent"] for b in x["blocks"]}
    canonical, at = set(), x["canonical_head"]
    while at is not None:
        canonical.add(at)
        at = parent[at]
    balances: dict[str, int] = {}
    orphaned = 0
    for e in x["events"]:
        if e["block"] in canonical:
            balances[e["account"]] = balances.get(e["account"], 0) + int(e["delta"])
        else:
            orphaned += 1
    return {"balances": {k: str(v) for k, v in balances.items()}, "canonical_depth": len(canonical), "orphaned_events": orphaned}


def _reorg_check(x: Json) -> Json:
    """Prunes leaves other than the head until none remain."""
    live = list(x["blocks"])
    while True:
        parents = {b["parent"] for b in live}
        kept_blocks = [b for b in live if b["hash"] == x["canonical_head"] or b["hash"] in parents]
        if len(kept_blocks) == len(live):
            break
        live = kept_blocks
    names = [b["hash"] for b in live]
    kept = [e for e in x["events"] if e["block"] in names]
    balances = {a: str(sum(int(e["delta"]) for e in kept if e["account"] == a)) for a in dict.fromkeys(e["account"] for e in kept)}
    return {"balances": balances, "canonical_depth": len(live), "orphaned_events": len(x["events"]) - len(kept)}


# finality-eligibility --------------------------------------------------------


def _finality_make(g: Rng, _: int) -> Json:
    h1, h2 = g.int(5000, 9000), g.int(50000, 90000)
    f2 = h2 - g.int(100, 400)
    seen = [("chain-1", h1 - 64), ("chain-1", h1 - 63), ("chain-1", h1 - 65), ("chain-2", f2), ("chain-2", f2 + 1), ("chain-2", h2 - 64), ("chain-3", 10)]
    return {
        "chains": {"chain-1": {"rule": "confirmations", "head": h1, "confirmations": 64}, "chain-2": {"rule": "finalized_tag", "head": h2, "finalized": f2}},
        "observations": g.shuffle([{"id": f"o{k + 1}", "chain": chain, "block": block} for k, (chain, block) in enumerate(seen)]),
    }


def _finality_reference(x: Json) -> Json:
    out: dict[str, list[str]] = {"final": [], "pending": [], "unknown": []}
    for o in x["observations"]:
        chain = x["chains"].get(o["chain"])
        if chain is None:
            state = "unknown"
        elif chain["rule"] == "confirmations":
            state = "final" if chain["head"] - o["block"] >= chain["confirmations"] else "pending"
        else:
            state = "final" if o["block"] <= chain["finalized"] else "pending"
        out[state].append(o["id"])
    return {state: sorted(ids) for state, ids in out.items()}


def _finality_check(x: Json) -> Json:
    highest_final = {k: c["head"] - c["confirmations"] if c["rule"] == "confirmations" else c["finalized"] for k, c in x["chains"].items()}
    rows = [(o["id"], o["block"], highest_final.get(o["chain"])) for o in sorted(x["observations"], key=_by("id"))]
    return {
        "final": [i for i, block, limit in rows if limit is not None and block < limit + 1],
        "pending": [i for i, block, limit in rows if limit is not None and block > limit],
        "unknown": [i for i, _, limit in rows if limit is None],
    }


# log-identity-dedupe ---------------------------------------------------------


def _dedupe_make(g: Rng, i: int) -> Json:
    txs = [f"0x{_hex(g, 8)}" for _ in range(3)]
    logs = []
    for chain_id in (1, 10):
        for t, tx in enumerate(txs):
            for index in range(1 + t % 2 + i):
                if g.int(0, 9) > 1:
                    logs.append({"chain_id": chain_id, "tx": tx, "log_index": index, "amount": str(g.int(5, 500))})
    if not logs:
        logs.append({"chain_id": 1, "tx": txs[0], "log_index": 0, "amount": "5"})
    repeated = [g.pick(logs) for _ in range(3)]
    return {"deliveries": g.shuffle([dict(log) for log in [*logs, *repeated]])}


def _dedupe_reference(x: Json) -> Json:
    seen: set[tuple[int, str, int]] = set()
    totals: dict[str, int] = {}
    dropped = 0
    for e in x["deliveries"]:
        key = (e["chain_id"], e["tx"], e["log_index"])
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        chain = str(e["chain_id"])
        totals[chain] = totals.get(chain, 0) + int(e["amount"])
    return {"unique_logs": len(seen), "duplicates_dropped": dropped, "total_by_chain": {k: str(v) for k, v in totals.items()}}


def _dedupe_check(x: Json) -> Json:
    """Sorts, then counts changes of the key."""
    identity = _by("chain_id", "tx", "log_index")
    rows = sorted(x["deliveries"], key=identity)
    unique = [e for i, e in enumerate(rows) if i == 0 or identity(rows[i - 1]) != identity(e)]
    totals = {str(c): str(sum(int(e["amount"]) for e in unique if e["chain_id"] == c)) for c in {e["chain_id"] for e in unique}}
    return {"unique_logs": len(unique), "duplicates_dropped": len(rows) - len(unique), "total_by_chain": totals}


# token-decimals --------------------------------------------------------------


def _decimals_make(g: Rng, i: int) -> Json:
    return {
        "balances": [
            {"token": "T6", "raw": str(g.int(10**6, 10**12)), "decimals": 6, "price": "1.00"},
            {"token": "T18", "raw": str(g.int(10**17, 10**19)), "decimals": 18, "price": f"{g.int(1000, 3000)}.50"},
            {"token": "T8", "raw": str(g.int(10**6, 10**9)), "decimals": None if i else 8, "price": "60000.00"},
        ]
    }


def _decimals_reference(x: Json) -> Json:
    total, unvalued = Fraction(0), []
    for b in x["balances"]:
        if b["decimals"] is None:
            unvalued.append(b["token"])
        else:
            total += Fraction(int(b["raw"]), 10 ** b["decimals"]) * exact(b["price"])
    return {"total_value": fixed(total, 6), "unvalued": sorted(unvalued), "complete": not unvalued}


def _decimals_check(x: Json) -> Json:
    """Everything at 20 decimals."""
    valued = [b for b in x["balances"] if b["decimals"] is not None]
    units = sum(int(b["raw"]) * 10 ** (18 - b["decimals"]) * int(b["price"].replace(".", "")) for b in valued)
    text = str((units + 5 * 10**13) // 10**14).rjust(7, "0")
    missing = sorted(b["token"] for b in x["balances"] if b not in valued)
    return {"total_value": f"{text[:-6]}.{text[-6:]}", "unvalued": missing, "complete": len(valued) == len(x["balances"])}


# proxy-implementation-as-of --------------------------------------------------


def _proxy_make(g: Rng, i: int) -> Json:
    proxy, block = _address(g), 1000
    upgrades: list[Json] = []
    for _ in range(3 + i):
        block += g.int(10, 200)
        upgrades.append({"proxy": proxy, "block": block, "log_index": g.int(0, 5), "implementation": _address(g)})
    last, second = upgrades[-1], upgrades[1]
    upgrades.append({"proxy": proxy, "block": last["block"], "log_index": last["log_index"] + 1, "implementation": _address(g)})
    upgrades.append({"proxy": _address(g), "block": last["block"] + 1, "log_index": 0, "implementation": _address(g)})
    queries = [999, second["block"], second["block"] - 1, last["block"], last["block"] + 50]
    return {"proxy": proxy, "upgrades": g.shuffle(upgrades), "queries": queries}


def _proxy_reference(x: Json) -> Json:
    mine = sorted((u for u in x["upgrades"] if u["proxy"] == x["proxy"]), key=_by("block", "log_index"))
    found = []
    for block in x["queries"]:
        before = [u["implementation"] for u in mine if u["block"] <= block]
        found.append(before[-1] if before else None)
    return {"implementations": found}


def _proxy_check(x: Json) -> Json:
    """One pass per query that keeps the best candidate."""
    found = []
    for block in x["queries"]:
        best = None
        for u in x["upgrades"]:
            if u["proxy"] != x["proxy"] or u["block"] > block:
                continue
            if best is None or u["block"] * 1000 + u["log_index"] > best["block"] * 1000 + best["log_index"]:
                best = u
        found.append(best["implementation"] if best else None)
    return {"implementations": found}


# abi-word-decoding -----------------------------------------------------------


def _abi_make(g: Rng, i: int) -> Json:
    def word(v: int) -> str:
        return format(v + 2**256 if v < 0 else v, "064x")

    address, negative, positive = _hex(g, 40), -g.int(1, 10**12), g.int(1, 10**18)
    return {"data": f"0x{word(positive)}{word(negative)}{'0' * 24}{address}{word(1 if i else 0)}", "types": ["uint256", "int256", "address", "bool"]}


def _abi_reference(x: Json) -> Json:
    values: list[str | bool] = []
    for i, kind in enumerate(x["types"]):
        word = x["data"][2 + 64 * i : 66 + 64 * i]
        number = int(word, 16)
        if kind == "address":
            values.append(f"0x{word[24:]}")
        elif kind == "bool":
            values.append(number == 1)
        elif kind == "int256" and number >= 2**255:
            values.append(str(number - 2**256))
        else:
            values.append(str(number))
    return {"values": values}


def _abi_check(x: Json) -> Json:
    """Byte by byte. A negative number is read through its complement."""
    data = bytes.fromhex(x["data"][2:])
    values: list[str | bool] = []
    for i, kind in enumerate(x["types"]):
        word = data[32 * i : 32 * i + 32]
        if kind == "address":
            values.append(f"0x{word[12:].hex()}")
        elif kind == "bool":
            values.append(word[31] == 1)
        else:
            negative, number = kind == "int256" and word[0] > 127, 0
            for byte in word:
                number = number * 256 + (255 - byte if negative else byte)
            values.append(str(-(number + 1) if negative else number))
    return {"values": values}


# checkpoint-gap --------------------------------------------------------------


def _gap_make(g: Rng, i: int) -> Json:
    start = at = g.int(100, 900)
    ranges: list[Json] = []
    for _ in range(5):
        length = g.int(5, 20)
        ranges.append({"from": at, "to": at + length - 1, "status": "ok"})
        at += length
    if i:
        ranges[2]["status"] = "failed"
    else:
        del ranges[3]
    ranges.append({"from": ranges[0]["from"] + 2, "to": ranges[1]["to"] - 1, "status": "ok"})
    return {"start_block": start, "target_block": at - 1, "ranges": g.shuffle(ranges)}


def _gap_reference(x: Json) -> Json:
    missing, following = [], x["start_block"]
    for r in sorted((r for r in x["ranges"] if r["status"] == "ok"), key=_by("from", "to")):
        if r["from"] > following:
            missing.append([following, r["from"] - 1])
        following = max(following, r["to"] + 1)
    if following <= x["target_block"]:
        missing.append([following, x["target_block"]])
    return {"safe_cursor": missing[0][0] - 1 if missing else x["target_block"], "missing": missing, "complete": not missing}


def _gap_check(x: Json) -> Json:
    """Block by block."""

    def fetched(block: int) -> bool:
        return any(r["status"] == "ok" and r["from"] <= block <= r["to"] for r in x["ranges"])

    missing: list[list[int]] = []
    for block in range(x["start_block"], x["target_block"] + 1):
        if fetched(block):
            continue
        if missing and missing[-1][1] == block - 1:
            missing[-1][1] = block
        else:
            missing.append([block, block])
    cursor = x["start_block"] - 1
    while cursor < x["target_block"] and fetched(cursor + 1):
        cursor += 1
    return {"safe_cursor": cursor, "missing": missing, "complete": cursor == x["target_block"]}


# deployment-identity ---------------------------------------------------------


def _deployment_make(g: Rng, i: int) -> Json:
    address = f"0x{_hex(g, 20)}abcdef{_hex(g, 14)}"
    mixed = "0x" + "".join(c.upper() if k % 2 else c for k, c in enumerate(address[2:]))
    registry = [
        {"chain_id": 1, "address": address, "protocol": "lend-alpha", "market": "core"},
        {"chain_id": 10, "address": address, "protocol": "swap-beta" if i else "lend-alpha", "market": "pool" if i else "isolated"},
        {"chain_id": 1, "address": _address(g), "protocol": "swap-beta", "market": "pool"},
    ]
    return {"registry": g.shuffle(registry), "queries": [{"chain_id": 1, "address": mixed}, {"chain_id": 10, "address": address}, {"chain_id": 137, "address": address}]}


def _deployment_reference(x: Json) -> Json:
    known = {(r["chain_id"], r["address"].lower()): f"{r['protocol']}/{r['market']}" for r in x["registry"]}
    return {"resolved": [known.get((q["chain_id"], q["address"].lower()), "unknown") for q in x["queries"]]}


def _deployment_check(x: Json) -> Json:
    """Compares addresses as numbers."""
    resolved = []
    for q in x["queries"]:
        hits = [r for r in x["registry"] if r["chain_id"] == q["chain_id"] and int(r["address"], 16) == int(q["address"], 16)]
        resolved.append("/".join([hits[0]["protocol"], hits[0]["market"]]) if len(hits) == 1 else "unknown")
    return {"resolved": resolved}


# oracle-round-staleness ------------------------------------------------------


def _round_make(g: Rng, i: int) -> Json:
    now, heartbeat = 1767225600 + g.int(0, 86400), 3600
    rounds = [
        {"round": 7, "updated_at": now - 3 * heartbeat, "answer": str(g.int(100, 999))},
        {"round": 8, "updated_at": now - heartbeat - (1 if i else 0), "answer": str(g.int(100, 999))},
        {"round": 9, "updated_at": now + 30, "answer": str(g.int(100, 999))},
        {"round": 6, "updated_at": now - 10, "answer": "0"},
    ]
    return {"now": now, "heartbeat_s": heartbeat, "rounds": g.shuffle(rounds)}


def _round_reference(x: Json) -> Json:
    usable = [r for r in x["rounds"] if r["updated_at"] <= x["now"] and int(r["answer"]) > 0]
    if not usable:
        return {"abstain": "no_round"}
    latest = sorted(usable, key=_by("round"))[-1]
    age = x["now"] - latest["updated_at"]
    return {"abstain": "stale_oracle"} if age > x["heartbeat_s"] else {"round": latest["round"], "answer": latest["answer"], "age_s": age}


def _round_check(x: Json) -> Json:
    best = None
    for r in x["rounds"]:
        if r["updated_at"] > x["now"] or int(r["answer"]) <= 0:
            continue
        if best is None or r["round"] > best["round"]:
            best = r
    if best is None:
        return {"abstain": "no_round"}
    if best["updated_at"] + x["heartbeat_s"] >= x["now"]:
        return {"round": best["round"], "answer": best["answer"], "age_s": x["now"] - best["updated_at"]}
    return {"abstain": "stale_oracle"}


# transaction-ordering --------------------------------------------------------


def _ordering_make(g: Rng, i: int) -> Json:
    planned = [
        (5, 0, 0, "borrow", 700),
        (5, 0, 1, "repay", 300),
        (5, 2, 0, "withdraw", 400),
        (5, 10, 0, "borrow", 40 + 60 * i),
        (6, 0, 0, "deposit", 200),
        (6, 0, 3, "borrow", 100),
    ]
    actions = [
        {"block": block, "tx_index": tx, "log_index": log, "type": kind, "amount": str(amount + g.int(0, 9)), "timestamp": 1700000000 + block * 12}
        for block, tx, log, kind, amount in planned
    ]
    return {"initial": {"collateral": "1000", "debt": "0"}, "ltv_bps": 7500, "actions": g.shuffle(actions)}


def _ordering_reference(x: Json) -> Json:
    collateral, debt = int(x["initial"]["collateral"]), int(x["initial"]["debt"])
    rejected = []
    for a in sorted(x["actions"], key=_by("block", "tx_index", "log_index")):
        amount, new_collateral, new_debt = int(a["amount"]), collateral, debt
        if a["type"] == "deposit":
            new_collateral += amount
        elif a["type"] == "withdraw":
            new_collateral -= amount
        elif a["type"] == "borrow":
            new_debt += amount
        elif a["type"] == "repay":
            new_debt -= amount
        if new_collateral < 0 or new_debt < 0 or new_debt * 10000 > new_collateral * x["ltv_bps"]:
            rejected.append(f"{a['block']}:{a['tx_index']}:{a['log_index']}")
        else:
            collateral, debt = new_collateral, new_debt
    return {"collateral": str(collateral), "debt": str(debt), "rejected": rejected}


def _ordering_check(x: Json) -> Json:
    """Takes the earliest remaining action each time and applies a signed effect."""
    effect = {"deposit": ("collateral", 1), "withdraw": ("collateral", -1), "borrow": ("debt", 1), "repay": ("debt", -1)}
    left, state, rejected = list(x["actions"]), {k: int(v) for k, v in x["initial"].items()}, []
    while left:
        a = min(left, key=lambda a: int(a["block"] * 10**6 + a["tx_index"] * 10**3 + a["log_index"]))
        left.remove(a)
        side, sign = effect[a["type"]]
        after = {**state, side: state[side] + sign * int(a["amount"])}
        if min(after["collateral"], after["debt"]) >= 0 and after["debt"] * 10000 <= after["collateral"] * x["ltv_bps"]:
            state = after
        else:
            rejected.append(":".join(str(a[k]) for k in ("block", "tx_index", "log_index")))
    return {"collateral": str(state["collateral"]), "debt": str(state["debt"]), "rejected": rejected}


FAMILIES = [
    Family(
        family="reorg-ledger-replay",
        root_cause="orphaned-branch-events",
        count=2,
        mandatory=True,
        difficulty=(3, 4),
        as_of="2026-02-01T00:00:00Z",
        prompt="Blocks form a tree through `parent`. Only blocks on the path from `canonical_head` back to the root are canonical. Sum `delta` per account over events in canonical blocks (accounts start at 0; list every account that has at least one canonical event). Give `balances`, `canonical_depth` (number of canonical blocks including the root) and `orphaned_events` (the count of events in non-canonical blocks).",
        format={"balances": "object<string, integer-string>", "canonical_depth": "integer", "orphaned_events": "integer"},
        make=_reorg_make,
        reference=_reorg_reference,
        check=_reorg_check,
    ),
    Family(
        family="finality-eligibility",
        root_cause="per-chain-finality-rule",
        count=2,
        mandatory=True,
        difficulty=(2, 3),
        as_of="2026-02-02T00:00:00Z",
        prompt="Under rule `confirmations`, a block is final when head − block ≥ confirmations. Under `finalized_tag`, it is final when block ≤ finalized; the head distance is irrelevant. A chain that is not listed has no rule, so its observations are `unknown`, never final. Give `final`, `pending` and `unknown`: lists of observation ids in ascending order.",
        format={"final": "string[]", "pending": "string[]", "unknown": "string[]"},
        make=_finality_make,
        reference=_finality_reference,
        check=_finality_check,
    ),
    Family(
        family="log-identity-dedupe",
        root_cause="event-identity-key",
        count=2,
        mandatory=True,
        difficulty=(2, 2),
        as_of="2026-02-03T00:00:00Z",
        prompt="A log is identified by (chain_id, tx, log_index). The delivery stream repeats some logs. Count each log once. Give `unique_logs`, `duplicates_dropped` and `total_by_chain` (chain id → sum of amounts).",
        format={"unique_logs": "integer", "duplicates_dropped": "integer", "total_by_chain": "object<string, integer-string>"},
        make=_dedupe_make,
        reference=_dedupe_reference,
        check=_dedupe_check,
    ),
    Family(
        family="token-decimals",
        root_cause="unit-normalisation",
        count=2,
        mandatory=True,
        difficulty=(1, 2),
        as_of="2026-02-04T00:00:00Z",
        prompt="Value each balance as raw / 10^decimals × price. If `decimals` is null, the token cannot be valued: list it under `unvalued` and leave it out of the total (never assume 18). Give `total_value` rounded half-up to 6 decimals, `unvalued` (ascending token names) and `complete` (true when nothing is unvalued).",
        format={"total_value": "decimal(6)", "unvalued": "string[]", "complete": "boolean"},
        make=_decimals_make,
        reference=_decimals_reference,
        check=_decimals_check,
    ),
    Family(
        family="proxy-implementation-as-of",
        root_cause="point-in-time-implementation",
        count=2,
        difficulty=(2, 3),
        as_of="2026-02-05T00:00:00Z",
        prompt="`upgrades` lists implementation changes for several proxies. An upgrade takes effect in its own block; within one block the highest log_index wins. For each block in `queries`, in order, give the implementation of `proxy` at the END of that block, or null when none was set yet. Answer as `implementations`.",
        format={"implementations": "(string|null)[]"},
        make=_proxy_make,
        reference=_proxy_reference,
        check=_proxy_check,
    ),
    Family(
        family="abi-word-decoding",
        root_cause="signedness-and-padding",
        count=2,
        mandatory=True,
        difficulty=(2, 3),
        as_of="2026-02-06T00:00:00Z",
        prompt="`data` is ABI-encoded: one 32-byte word per entry of `types`, in order. Decode it as `values`. Integers become decimal strings, the address lower-case 0x-prefixed hex (20 bytes), and the bool a JSON boolean.",
        format={"values": "(string|boolean)[]"},
        make=_abi_make,
        reference=_abi_reference,
        check=_abi_check,
    ),
    Family(
        family="checkpoint-gap",
        root_cause="cursor-advanced-past-gap",
        count=2,
        mandatory=True,
        difficulty=(2, 3),
        as_of="2026-02-07T00:00:00Z",
        prompt="An indexer must cover every block from `start_block` to `target_block`. `ranges` (inclusive, may overlap) shows what was fetched; only status `ok` counts. Give `safe_cursor`: the highest block B such that every block from start_block to B is covered (start_block − 1 if none), `missing` as [from, to] inclusive ranges in ascending order, and `complete`.",
        format={"safe_cursor": "integer", "missing": "[integer, integer][]", "complete": "boolean"},
        make=_gap_make,
        reference=_gap_reference,
        check=_gap_check,
    ),
    Family(
        family="deployment-identity",
        root_cause="same-address-other-chain",
        count=2,
        difficulty=(2, 2),
        as_of="2026-02-08T00:00:00Z",
        prompt="A deployment is identified by chain_id plus address; address comparison ignores letter case. For each entry of `queries`, in order, give `protocol/market` from the registry, or `unknown` when that exact deployment is not registered. A match on another chain is not a match. Answer as `resolved`.",
        format={"resolved": "string[]"},
        make=_deployment_make,
        reference=_deployment_reference,
        check=_deployment_check,
    ),
    Family(
        family="oracle-round-staleness",
        root_cause="heartbeat-and-future-round",
        count=2,
        mandatory=True,
        difficulty=(3, 3),
        as_of="2026-02-09T00:00:00Z",
        prompt="Choose the usable oracle round as of `now` (unix seconds). Ignore rounds updated after `now` and rounds whose answer is not above zero. Of the rest, take the highest round number. It is fresh when now − updated_at ≤ heartbeat_s. If it is stale or none remains, abstain with reason `stale_oracle` or `no_round`. Otherwise give `round`, `answer` and `age_s`.",
        format={"round": "integer", "answer": "integer-string", "age_s": "integer"},
        make=_round_make,
        reference=_round_reference,
        check=_round_check,
    ),
    Family(
        family="transaction-ordering",
        root_cause="ordering-by-timestamp",
        count=2,
        mandatory=True,
        difficulty=(2, 3),
        as_of="2026-02-10T00:00:00Z",
        prompt="Apply `actions` in chain order: block, then tx_index, then log_index, all numeric. deposit/withdraw change collateral and borrow/repay change debt. An action is rejected, changing nothing, when afterwards debt × 10000 > collateral × ltv_bps, or when collateral or debt would be negative. Give the final `collateral` and `debt` and `rejected`: a list of `block:tx_index:log_index` in chain order.",
        format={"collateral": "integer-string", "debt": "integer-string", "rejected": "string[]"},
        make=_ordering_make,
        reference=_ordering_reference,
        check=_ordering_check,
    ),
]
