"""Changes claims and evidence in the ways that decide trust: signs, units, negations, bounds, order, letter case and look-alike letters."""

from __future__ import annotations

import json
import random
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures"
SWAPS = [
    ("seconds", "minutes"), ("ms", "s"), ("%", " bps"), ("%", " percentage points"), ("at least", "at most"), ("until", "from"), ("before", "after"),
    ("more", "less"), ("Base", "Arbitrum"), ("mainnet", "Sepolia"), ("ETH", "gwei"), ("million", "thousand"), ("is", "is not"), ("is", "was"),
    ("minimum", "maximum"), ("v2", "v3"), ("UTC", "CEST"), ("days", "weeks"), ("USD", "USDC"), ("true", "false"), ("two", "three"), ("the", "every"),
    ("default", "maximum"), ("may", "will"), ("=", "==="), (":", " ="), (",", ""), ("KiB", "kB"), ("half", "a third"), ("-", "\u2212"),
]
INSERTS = [
    "not ", "never ", "no longer ", "about ", "exactly ", "only ", "because ", "safely ", "currently ", "nearly ", "up to ", "at least ", "since ", "until ",
    "-", "~", ">", "<=", "≤ ", "$", "€", "0", ".", ",", " and a half", " million", "k", " per day", " hourly", "// ", "# ", "`", "**", "\n", "\n\n", "; ", ": ", "? ",
    "\n- ", "\n## Rejected\n\n", "{", "}", "  ", "2026-02-30 ", "1 March 2026 ", "2026-03 ", "14:05 UTC ", "0x12ab…9fcd ", "0xabcdef ", "1.4.2 ", "v3 ", "v3Router ",
    "chain 8453 ", "mainnet ", "Base Sepolia ", "1714521600 ", "Audit ", "the model can ", "decimals: 6 ", "in thousands ", "UTC+9 ", "a dozen ", "twice ", "[1,2,3] ",
    "\u00a0", "\u200b", "\u2028", "\ufeff", "\x85", "\x1c", "\u017f", "\u212a", "İ", "ı", "ß", "µs", "μs", "٣", "é", "e\u0301", "\U0001d400", "\U0001f600", "\ud800",
    "x_y = 5", "TTL_S: 300", "This is no longer true.", "It was changed in May.", "But only on Base.", "TODO", "users can ", "live", "score ",
]
SOURCES = [
    "export const TTL_S = 300;\nexport const CAP_X = 24 * 60 * 60; // seconds\nlet retry_ms = 1_500;", "[limits]\nCAP_X = 5\nmode = \"fast\"\nenabled = true",
    "limits:\n  CAP_X: 5\n  ttl_s: -300\n  name: 'a b'", "## Payouts\n\nThe vault pays out every hour. It keeps a reserve of 5 ETH.\n\nWithdrawals are open.",
    "| market | cap |\n| wstETH | 9,000 |\n| rETH | 2,500 |", "wstETH market: cap 9,000 WETH\nrETH market: cap 2,500 WETH; fee 30 bps",
    "The balance change is -5 units. The cap is ≤ 5 mUSD. About 3,200 swaps ran on 2026-03-01.", "The window opens at 14:00 UTC and closes at 16:30 UTC until 2026-04-01.",
    "The change was announced on 2026-03-01 and takes effect 14 days later. Fixed in 1.4.0.", "Use rose from 40% to 50%. The fee is 0.05% per day at 12 seconds per block over 7200 blocks.",
    "Amounts are base units with 6 decimals. amount = 250000000", "\U0001f600 Übergang: the \U00010428esert pool holds 5 ETH. The limit is 5\u212a tokens.",
]


def cases() -> list[dict[str, Any]]:
    """The committed claim sets: [{claim, evidence: {label: {text, contested, unchecked}}}]"""
    out = []
    for f in ("v1", "v2", "v3"):
        for c in json.loads((FIXTURES / f"claim-cases.{f}.json").read_text("utf-8"))["cases"]:
            pairs = c.get("contested", [])
            out.append({"claim": c["claim"], "evidence": {
                k: {"text": t, "contested": [x for p in pairs if k in p for x in p if x != k], "unchecked": False} for k, t in c["evidence"].items()
            }})
    return out


def _swap(r: random.Random, s: str) -> str:
    a, b = r.choice([x for x in (*SWAPS, *((b, a) for a, b in SWAPS)) if x[0] in s] or [("", "")])
    at = [m.start() for m in re.finditer(re.escape(a), s)] if a else []
    return s[: (i := r.choice(at))] + b + s[i + len(a) :] if at else s


def _number(r: random.Random, s: str) -> str:
    found = list(re.finditer(r"\d[\d,.]*", s))
    if not found:
        return s
    m = r.choice(found)
    n = m[0].replace(",", "").strip(".")
    try:
        v = float(n)
    except ValueError:
        return s
    new = r.choice([str(int(v) + 1), str(int(v) * 1000), f"{int(v):,}", f"{v / 1000:g}", f"{v / 60:g}", f"{v * 100:g}", f"-{n}", f"{n}.0", f"{int(v)}e3", n[:-1] or "0"])
    return s[: m.start()] + new + s[m.end() :]


def _case(r: random.Random, s: str) -> str:
    return r.choice([str.upper, str.lower, str.title, str.swapcase])(s)


def _insert(r: random.Random, s: str) -> str:
    i = r.choice([0, len(s), r.randrange(len(s) + 1), *(m.end() for m in re.finditer(r"\s", s))])
    return s[:i] + r.choice(INSERTS) + s[i:]


def _cut(r: random.Random, s: str) -> str:
    a, b = sorted((r.randrange(len(s) + 1), r.randrange(len(s) + 1)))
    return r.choice([s[a:b], s[:a] + s[b:], s[a:], s[:b]])


def _reorder(r: random.Random, s: str) -> str:
    sep = r.choice([". ", " ", "\n", ", "])
    parts = s.split(sep)
    r.shuffle(parts)
    return sep.join(parts)


CHANGES = [_swap, _swap, _number, _number, _case, _insert, _insert, _insert, _cut, _reorder]


def change(r: random.Random, s: str) -> str:
    for _ in range(r.choice([1, 1, 1, 2, 3])):
        s = r.choice(CHANGES)(r, s)
    return s


def mutations(n: int, seed: int = 11) -> list[dict[str, Any]]:
    r, base = random.Random(seed), cases()
    base += [{"claim": {"text": "", "quote": "", "evidence": ["E1"]}, "evidence": {"E1": {"text": s, "contested": [], "unchecked": False}}} for s in SOURCES for _ in range(8)]
    out = []
    while len(out) < n:
        c = deepcopy(r.choice(base))
        claim, first = c["claim"], c["evidence"][c["claim"]["evidence"][0]]
        kind = r.randrange(10)
        if kind < 3 or not claim["text"]:
            # A sentence or a line of the source itself, which is what the literal rule looks at.
            part = r.choice([p for p in re.split(r"(?<=[.!?])\s+|\n", first["text"]) if p.strip()] or ["x"])
            claim["text"] = claim["quote"] = part.strip()
            if m := re.search(r"([A-Za-z_$][\w$]*)[\"']?\s*[:=]\s*([^,;\n]+)", part):
                claim["text"] = r.choice([claim["text"], f"`{m[1]}` is {m[2]}.", f"the value {m[1]} equals {m[2]}", f"`{m[1]}` is set to `{m[2]}`"])
        if r.random() < 0.75:
            claim["text"] = change(r, claim["text"])
        if r.random() < 0.35:
            first["text"] = change(r, first["text"])
        if r.random() < 0.25:
            text = first["text"]
            a = r.randrange(len(text) + 1)
            claim["quote"] = text[a : a + r.choice([9, 30, 80, 400])]
        if r.random() < 0.05:
            claim["text"] = r.choice(base)["claim"]["text"] or claim["text"]
        if r.random() < 0.04:
            first["unchecked"] = True
        if r.random() < 0.04:
            c["evidence"]["E9"] = {"text": "Another source disagrees.", "contested": [], "unchecked": False}
            first["contested"] = ["E9"]
            claim["evidence"] = r.choice([claim["evidence"], [*claim["evidence"], "E9"]])
        out.append(c)
    return out


_AMOUNT_UNITS = ["seconds", "s", "ms", "minutes", "hours", "days", "weeks", "months", "years", "%", " percent", "bps", " percentage points", "ETH", "gwei", "wei", "USD", "cents",
                 "USDC", "tokens", "blocks", "KiB", "MB", "GiB", "Mbit", "", "", "", "units"]
_FRAMES = [
    "The {n} is {a}.", "The {n} is at least {a}.", "The {n} is at most {a}.", "The default {n} is {a}.", "The {n} went from {a} to {b}.", "The {n} rose from {a} to {b}.",
    "The {n} fell by {a}.", "The {n} is {a}, more than {b}.", "{a} is less than {b}.", "The total {n} is {a}.", "The {n} is about {a}.", "The {n} is over {a}.", "The {n} is nearly {a}.",
    "{n}_ms = {a}", "{n}: {a} // seconds", "| {n} | {a} |\n| other_cap | {b} |", "The {n} holds {a} since block {b}.", "The {n} is {a} per day.", "The {n} is {a} per year.",
    "One {n} takes {a} per block for {b} blocks.", "Exactly {a} remain in the {n}.", "The {n} is half of {a}.", "The {n} doubled to {a}.", "[{a}, {b}, 7]", "Between {a} and {b} ran.",
    "{n} opens at 14:{c} UTC and closes at 16:{c} UTC.", "The {n} has 6 decimals: {a}.", "USD thousands: {a}", "The {n} was {a} on 2026-03-{c}.", "Version 1.{c}.0 has {a}.",
]


def amount_pairs(n: int, seed: int = 5) -> list[dict[str, Any]]:
    """Short sentences about amounts, where claim and source share their numbers, so that every arithmetic rule is reached."""
    r, out = random.Random(seed), []

    def amount(pool: list[float]) -> str:
        v = r.choice(pool) * r.choice([*[1] * 14, 2, 0.5, 60, 1 / 60, 24, 1000, 0.001, 100, 0.01, 1.03, 0.97, 7])
        text = r.choice([f"{v:g}", f"{v:g}", f"{round(v):,}", f"{round(v)}", f"{v:.1f}", f"{v:.2f}", f"{round(v)}_000", "two", "twenty-five", "a dozen", "an", f"{v / 1e6:.1f} million", f"{round(v)}k"])
        unit = r.choice(_AMOUNT_UNITS)
        return f"{r.choice(['', '', '', '', '$', '-', '~', '€'])}{text}{'' if unit in ('%', '') else ' ' * r.choice([1, 1, 1, 0])}{unit}"

    while len(out) < n:
        pool = [float(r.choice([1, 2, 5, 12, 30, 40, 50, 60, 120, 300, 1500, 7200, 86400, 250000000, 0.05, 1.5])) for _ in range(2)]
        fill = lambda f: f.format(n=r.choice(["cap", "delay", "fee"]), a=amount(pool), b=amount(pool), c=r.choice(["05", "10", "30"]))
        source = r.choice([" ", "\n"]).join(fill(r.choice(_FRAMES)) for _ in range(r.choice([1, 2, 3])))
        a = r.choice([0, 0, r.randrange(len(source))])
        out.append({"claim": {"text": fill(r.choice(_FRAMES)), "quote": source[a : a + 300], "evidence": ["E1"]}, "evidence": {"E1": {"text": source, "contested": [], "unchecked": False}}})
    return out
