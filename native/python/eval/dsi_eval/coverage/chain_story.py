"""Synthetic block histories for the chain comparison, and what a source has to say about them.

Every network gets the same history: a first branch a1 to a5, then a longer one that replaces a4 and a5 with b4 to b6. After
that a block arrives whose parent, or whose parent's logs, are not known yet. A third branch c contradicts a final block.
The expected answers follow from this text, and not from any program.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

Json = dict[str, Any]
Ask = tuple[str, Json]
GENESIS = "genesis"
_START = datetime(2026, 1, 1, tzinfo=UTC)
_LOGS = 2  # in each block


def _time(seconds: int) -> str:
    return (_START + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Network:
    """`step` is 2 where every second position stays empty. `by_work`: the most work selects the chain, and nothing is final."""

    name: str
    id: str
    step: int = 1
    by_work: bool = False

    def at(self, n: int) -> int:
        return 100 + self.step * n

    def header(self, name: str, n: int, parent: str) -> Json:
        out = {"network": self.id, "op": "header", "hash": name, "position": self.at(n), "parent": parent}
        out |= {"effective_at": _time(12 * n), "observed_at": _time(12 * n + 3), "source_generation": "synthetic/1"}
        if self.step > 1:
            out["parent_position"] = self.at(n - 1)
        if self.by_work:
            out["work"] = "10"
        return out

    def logs(self, name: str, n: int) -> Json:
        items = [{"ordinal": i, "account": name, "delta": "1"} for i in range(_LOGS)]
        return {"network": self.id, "op": "logs", "block_hash": name, "total": _LOGS, "items": items, "observed_at": _time(12 * n + 4), "source_generation": "synthetic/1"}

    def block(self, name: str, n: int, parent: str) -> list[Json]:
        return [self.header(name, n, parent), self.logs(name, n)]

    def branch(self, tag: str, first: int, last: int, parent: str) -> list[Json]:
        names = [parent, *(f"{tag}{n}" for n in range(first, last + 1))]
        return [m for i, n in enumerate(range(first, last + 1)) for m in self.block(names[i + 1], n, names[i])]

    def head(self, name: str, seq: int) -> list[Json]:
        return [] if self.by_work else [{"network": self.id, "op": "head", "hash": name, "seq": seq}]

    def final(self) -> list[Json]:
        return [] if self.by_work else [{"network": self.id, "op": "finalized", "position": self.at(2), "hash": "a2"}]


NETWORKS = (
    Network("ethereum", "eip155:1"),
    Network("bitcoin", "bip122:000000000019d6689c085ae165831e93", by_work=True),
    Network("solana", "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", step=2),
    Network("base", "eip155:8453"),
)


@dataclass(frozen=True)
class Stage:
    """One state of one source. `kit` is the fixture for the website's kit. `expected` has a question and its answer for each label."""

    network: Network
    name: str
    messages: Sequence[Json]
    restart: bool = False
    kit: Json | None = None
    expected: Sequence[tuple[str, Ask, str]] = ()

    @property
    def id(self) -> str:
        return f"{self.network.name}/{self.name}"


def _fixture(net: Network, tip: str, branch: str) -> Json:
    """What the kit has to find: the head, the final block, block 4 and every log from block 1 to the head."""
    n = int(tip[1:])
    out: Json = {"network": {"networkId": net.id, "genesisHash": GENESIS}, "head": {"number": net.at(n), "hash": tip}}
    if not net.by_work:
        out["finalized"] = {"number": net.at(2), "hash": "a2"}
    out["block"] = {"number": net.at(4), "hash": f"{branch}4", "parentHash": "a3"}
    out["logs"] = {"fromBlock": net.at(1), "toBlock": net.at(n), "count": _LOGS * n}
    return out


def stages(net: Network) -> list[Stage]:
    first = [*net.branch("a", 1, 5, "g"), *net.final(), *net.head("a5", 1)]
    both = [*first, *net.branch("b", 4, 6, "a3"), *net.head("b6", 2)]
    no_header = [*both, *net.block("b8", 8, "b7"), *net.head("b8", 3)]
    no_logs = [*both, net.header("b7", 7, "b6"), *net.block("b8", 8, "b7"), *net.head("b8", 3)]
    latest: Ask = ("getHead", {"tag": "latest"})
    final: Ask = ("getHead", {"tag": "finalized"})

    def by_hash(name: str) -> Ask:
        return ("getBlock", {"blockHash": name})

    def logs(last: int) -> Ask:
        return ("getLogs", {"fromBlock": net.at(1), "toBlock": net.at(last)})

    after = [
        ("a replaced block", by_hash("a4"), "unavailable:orphaned"),
        ("the replaced head", by_hash("a5"), "unavailable:orphaned"),
        ("the new block", by_hash("b4"), "b4"),
        ("the final block", final, "unsupported:no_protocol_finality" if net.by_work else "a2"),
        ("a block above the head", ("getBlock", {"block": net.at(9)}), "unavailable:block_not_held"),
        ("a block that never was", by_hash("x1"), "unavailable:block_not_held"),
    ]
    if net.step > 1:
        after.append(("an empty position", ("getBlock", {"block": net.at(3) + 1}), "unavailable:block_not_held"))
    # Work decides without a header only for blocks that are connected. So that head stays where it was.
    hole = [
        ("the head behind a missing header", latest, "b6" if net.by_work else "unavailable:head_unresolved"),
        # The announced head may belong to another branch, so only what is final is sure.
        ("logs below the hole", logs(6), "b6" if net.by_work else "unavailable:canonical_head_unresolved"),
        ("logs up to the final block", logs(2), "a2"),
        ("logs over the hole", logs(8), "unavailable:range_end_is_not_a_block" if net.step > 1 else "unavailable:block_not_held"),
        ("a block behind the hole", by_hash("b8"), "unavailable:not_canonical"),
    ]
    lacking = [
        ("the head behind missing logs", latest, "b8"),
        ("logs below the missing ones", logs(6), "b6"),
        ("logs over the missing ones", logs(8), "unavailable:logs_incomplete"),
    ]
    out = [
        Stage(net, "before the fork", first, kit=_fixture(net, "a5", "a")),
        Stage(net, "after the fork", both, kit=_fixture(net, "b6", "b"), expected=after),
        Stage(net, "after a restart", both, restart=True, kit=_fixture(net, "b6", "b"), expected=after),
        Stage(net, "a missing header", no_header, expected=hole),
        Stage(net, "the header arrived", [*no_header, *net.block("b7", 7, "b6")], kit=_fixture(net, "b8", "b")),
        Stage(net, "missing logs", no_logs, expected=lacking),
        Stage(net, "the logs arrived", [*no_logs, net.logs("b7", 7)], kit=_fixture(net, "b8", "b")),
    ]
    return out if net.by_work else [*out, halted(net)]


def halted(net: Network) -> Stage:
    """A branch that replaces a final block. Nothing may be answered any more, not even what was right before."""
    first = [*net.branch("a", 1, 5, "g"), *net.final(), *net.head("a5", 1)]
    asked: list[Ask] = [("identifyNetwork", {}), ("getHead", {"tag": "latest"}), ("getHead", {"tag": "finalized"}), ("getBlock", {"blockHash": "a1"})]
    asked.append(("getLogs", {"fromBlock": net.at(1), "toBlock": net.at(1)}))
    expected = [(f"{op} {' '.join(map(str, q.values()))}".strip(), (op, q), "unavailable:halted:finalized_conflict") for op, q in asked]
    return Stage(net, "a final block is contradicted", [*first, *net.branch("c", 2, 9, "a1"), *net.head("c9", 9)], expected=expected)
