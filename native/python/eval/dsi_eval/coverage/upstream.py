"""Compares the website's coverage calculator, at three pinned revisions, with this reference."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..core.canonical import digest, number
from ..core.errors import DsiError
from ..core.exact import ceil, fixed
from .generate import QUERY, SOURCE, observed, row, snapshot
from .pinned import ask_website, load_lock, website
from .shares import coverage
from .snapshot import SCHEMA

SCHEMA_ID = "dsi.coverage-upstream-comparison/1"
# The website's decision format, for the same scenarios as QUERY.
DECISION: dict[str, Any] = {
    "overrides": {},
    "family_by_home_chain": {},
    "supported_evm_home_chains": ["ethereum", "base", "arbitrum-one"],
    "scenarios": [
        {"id": "today", "adds": []},
        {"id": "any-evm", "any_evm": True, "adds": []},
        {"id": "evm-bitcoin", "any_evm": True, "adds": ["utxo"]},
        {"id": "evm-solana", "any_evm": True, "adds": ["solana"]},
    ],
}
_COLUMNS = "rank,coingecko_id,market_cap_usd,asset_type,home_chain,chain_family,retrieved_at_utc,source_url"
_TIME, _URL = str(SOURCE["retrieved_at"]), "synthetic://x"
_LARGEST_GAP = 10**6  # in parts per 10^18, so 10^-12


def to_csv(s: Mapping[str, Any]) -> str:
    lines = [_COLUMNS]
    for i, r in enumerate(s["rows"], 1):
        lines.append(",".join([str(i), r["asset_id"], r["market_cap"]["value"], r["asset_class"], r["home_network"], r["family"], _TIME, _URL]))
    return "\n".join(lines)


def _of(rows: Sequence[Any], **over: Any) -> dict[str, Any]:
    return {"schema": SCHEMA, "currency": "USD", "sources": [SOURCE], "rows": list(rows), **over}


def _cap(value: str) -> dict[str, Any]:
    return {"market_cap": observed(value)}


def pair(*more: Any, **over: Any) -> dict[str, Any]:
    """Two assets: covered 5 and not covered 3, so today = 5/8. `over` changes the second one."""
    return _of([row(1, **_cap("5")), row(2, **{"home_network": "bitcoin", "family": "utxo", **_cap("3"), **over}), *more])


@dataclass(frozen=True)
class Defect:
    """An input that cannot support the calculation: as a change to the website's CSV, and in this format."""

    id: str
    edit: Callable[[str], str]
    snapshot: dict[str, Any]


def _swap(old: str, new: str, times: int = 1) -> Callable[[str], str]:
    return lambda csv: csv.replace(old, new, times)


def _append(line: str) -> Callable[[str], str]:
    return lambda csv: f"{csv}\n{line}"


def _asset(name: str, cap: str, home: str, family: str) -> str:
    return f"3,{name},{cap},native_l1,{home},{family},{_TIME},{_URL}"


DEFECTS = (
    Defect("blank_cap", _swap(",3,", ",,"), pair(**_cap(""))),
    Defect("space_cap", _swap(",3,", ", ,"), pair(**_cap(" "))),
    Defect("negative_cap", _swap(",3,", ",-3,"), pair(**_cap("-3"))),
    Defect("nan_cap", _swap(",3,", ",NaN,"), pair(**_cap("NaN"))),
    Defect("infinite_cap", _swap(",3,", ",Infinity,"), pair(**_cap("Infinity"))),
    Defect("hex_cap", _swap(",3,", ",0x10,"), pair(**_cap("0x10"))),
    Defect("repeated_asset", _append(_asset("syn:asset-1", "5", "ethereum", "evm")), pair(row(1, **_cap("5")))),
    Defect("same_asset_other_case", _append(_asset("SYN:Asset-1", "5", "ethereum", "evm")), pair(row(1, **_cap("5"), asset_id="SYN:Asset-1"))),
    Defect("misspelled_class", _swap("3,native_l1", "3,Native_L1"), pair(asset_class="Native_L1")),
    Defect("unknown_home_other_case", _swap("bitcoin,utxo", "Unknown,evm"), pair(home_network="Unknown", family="evm")),
    Defect(
        "network_with_two_families",
        _append(_asset("syn:asset-3", "8", "bitcoin", "evm")),
        pair(row(3, **_cap("8"), home_network="bitcoin", family="evm")),
    ),
    Defect("bad_retrieval_time", _swap(_TIME, "yesterday", -1), {**pair(), "sources": [{**SOURCE, "retrieved_at": "yesterday"}]}),
    Defect(
        "rank_contradicts_cap",
        _swap(",3,", ",300,"),
        _of([row(1, **_cap("5"), rank=1), row(2, home_network="bitcoin", family="utxo", **_cap("300"), rank=2)]),
    ),
    Defect("no_native_asset", _swap("native_l1", "stablecoin", -1), _of([row(1, asset_class="stablecoin")])),
    Defect("zero_total", lambda csv: csv.replace(",3,", ",0,", 1).replace(",5,", ",0,", 1), _of([row(1, **_cap("0")), row(2, **_cap("0"))])),
    Defect("malformed_row", _append("private-marker,broken"), _of([row(1), "private-marker"])),
)


def _is_number(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool)


def judged(answer: Mapping[str, Any]) -> str:
    """What the website said about one input, in a few words."""
    if answer.get("crashed"):
        return "crashed"
    if answer.get("refused"):
        return "refused_and_repeats_input" if answer.get("repeats_input") else "refused"
    share = answer["ok"]["native_assets"]["scenarios"][0]["cap_share"]
    if _is_number(share):
        return f"share {number(float(fixed(Fraction(share), 6, 'half_away')))}"
    return f"share {'null' if share is None else share['nonfinite']}"


def own(s: Any) -> str:
    """What this reference says about the same input."""
    try:
        result = coverage(s, QUERY)
    except DsiError as error:
        return f"refused:{error.code}"
    native = result["cohorts"]["native"]
    if result["rank_conflicts"]:
        return f"rank_conflict_listed, share {fixed(Fraction(float(native['scenarios'][0]['share']['decimal'])), 6)}"
    return f"withheld:{native['reason']}" if native["status"] == "withheld" else f"share {native['scenarios'][0]['share']['decimal']}"


def gap(share: Any, exact: str) -> int:
    """|share - exact| in parts per 10^18, rounded up."""
    return ceil(abs(Fraction(share) - Fraction(exact)) * 10**18)


@dataclass
class _Tally:
    agree: int = 0
    both_decline: int = 0
    disagree: int = 0
    only_reference_declines: int = 0
    shares_compared: int = 0
    largest_gap_e18: int = 0
    seen: dict[str, Any] = field(default_factory=dict)

    def add(self, mine: Mapping[str, Any], theirs: Mapping[str, Any]) -> None:
        cohorts = [mine["cohorts"][name] for name in ("native", "all")]
        # The website reports both cohorts or neither. This reference decides each one alone.
        if any(c["status"] != "computed" for c in cohorts):
            if theirs.get("crashed"):
                self.disagree += 1
            elif theirs.get("refused"):
                self.both_decline += 1
            else:
                self.only_reference_declines += 1
        elif theirs.get("ok") and all([self._same(c, theirs["ok"][name]) for c, name in zip(cohorts, ("native_assets", "all_top_n"), strict=True)]):
            self.agree += 1
        else:
            self.disagree += 1

    def _same(self, mine: Mapping[str, Any], theirs: Mapping[str, Any]) -> bool:
        ok = theirs["n"] == mine["assets"]
        for s, u in zip(mine["scenarios"], theirs["scenarios"], strict=True):
            self.shares_compared += 1
            if not _is_number(u["cap_share"]):  # NaN and Infinity arrive as a name
                ok = False
                continue
            distance = gap(u["cap_share"], s["share"]["exact"])
            self.largest_gap_e18 = max(self.largest_gap_e18, distance)
            ok = ok and distance <= _LARGEST_GAP and u["entities"] == s["assets"]
        return ok

    def report(self) -> dict[str, Any]:
        names = ("agree", "both_decline", "disagree", "only_reference_declines", "shares_compared")
        return {**{name: getattr(self, name) for name in names}, "largest_gap_e18": str(self.largest_gap_e18)}


def tally(mine: Sequence[Mapping[str, Any]], theirs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    t = _Tally()
    for a, b in zip(mine, theirs, strict=True):
        t.add(a, b)
    return t.report()


def compare(repo: str | Path | None, *, seed: str = "coverage-20261224", runs: int = 2000) -> dict[str, Any]:
    clone, lock = website(repo), load_lock("upstream/lock.json")
    cases = [snapshot(f"{seed}:{i}", 1 + i % 40) for i in range(runs)]
    jobs = [{"csv": to_csv(s), "decision": DECISION} for s in cases]
    reference, plain = [coverage(s, QUERY) for s in cases], to_csv(pair())
    asked = [*jobs, *({"csv": text, "decision": DECISION} for text in (*(d.edit(plain) for d in DEFECTS), plain))]
    report = {}
    for name, revision in lock["revisions"].items():
        got = ask_website(clone, revision["commit"], {lock["file"]: revision["sha256"]}, "upstream/child.mjs", asked, lock["file"])
        found = {d.id: judged(answer) for d, answer in zip(DEFECTS, got[runs:-1], strict=True)}
        report[name] = {**tally(reference, got[:runs]), "valid_pair": judged(got[-1]), "defects": found}
    body = {
        "schema": SCHEMA_ID,
        "lock": digest(lock),
        "seed": seed,
        "runs": runs,
        "input_digest": digest(jobs),
        "reference": {"valid_pair": own(pair()), "defects": {d.id: own(d.snapshot) for d in DEFECTS}},
        "upstream": report,
    }
    return {**body, "digest": digest(body)}
