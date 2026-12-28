"""The foundation against the legacy implementation, on generated input."""

from __future__ import annotations

import json
import random
import struct
import subprocess
from copy import deepcopy
from typing import Any

from legacy import legacy, needs_legacy
from samples import sample

from dsi_intelligence.core import kit
from dsi_intelligence.core.canonical import canonical, digest, pretty
from dsi_intelligence.core.contracts import CONTRACTS, problems
from dsi_intelligence.core.jsre import js
from dsi_intelligence.core.times import utc_ms

pytestmark = needs_legacy
R = random.Random(7)
ODD = [None, True, False, 0, 1, -1, 2, "", "x", "actor.owner", "2026-02-30T00:00:00Z", "2026-01-01T00:00:00Z", [], {}, [1], "a\n", "a" * 64, "a" * 64 + "\n", "٣"]


def number() -> float:
    while True:
        v = struct.unpack("<d", R.randbytes(8))[0]
        if v == v and abs(v) != float("inf"):
            return v


def text() -> str:
    pool = 'aZ09 _-"\\/\n\t\x00\x1f\x7f\u0085é\u00adß\u200b\u2028\u2029\ufeff\uffff\U0001f600\U000e0041İıſ٣ﬁ'
    return "".join(R.choice(pool) for _ in range(R.randrange(12)))


def value(depth: int = 0) -> Any:
    k = R.randrange(8 if depth < 3 else 6)
    if k == 6:
        return [value(depth + 1) for _ in range(R.randrange(4))]
    if k == 7:
        return {text(): value(depth + 1) for _ in range(R.randrange(5))}
    return [None, True, number(), R.randrange(-(2**53) + 1, 2**53), text(), R.choice([1e21, 1e-7, 0.1, 1.0, -0.0, 123456789012345680000.0, 5e-324])][k]


def test_canonical_bytes_and_digests_are_equal() -> None:
    values = [value() for _ in range(3000)]
    for name, ours in (("canonical", canonical), ("digest", digest), ("pretty", pretty)):
        theirs = legacy([("src/lib/canonical.mjs", name, [v]) for v in values])
        for v, t in zip(values, theirs, strict=True):
            assert ours(v) == t["ok"], repr(v)


def places(v: Any, at: tuple = ()) -> list[tuple]:
    out = [at]
    for k, x in v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ():
        out += places(x, (*at, k))
    return out


def damage(v: Any) -> Any:
    v = deepcopy(v)
    for _ in range(R.choice([1, 1, 2])):
        at = R.choice(places(v))
        if not at:
            continue
        parent = v
        for k in at[:-1]:
            parent = parent[k]
        how = R.randrange(4)
        if how == 0:
            del parent[at[-1]]
        elif how == 1 and isinstance(parent, dict):
            parent["extra/~key"] = 1
        else:
            parent[at[-1]] = deepcopy(R.choice(ODD))
    return v


def test_contracts_accept_and_refuse_the_same_values_for_the_same_reasons() -> None:
    cases = [(n, damage(sample(n))) for n in CONTRACTS for _ in range(700)] + [(n, sample(n)) for n in CONTRACTS]
    theirs = legacy([("src/contracts/index.mjs", "problems", [n, v]) for n, v in cases])
    for (n, v), t in zip(cases, theirs, strict=True):
        assert problems(n, v) == t["ok"], (n, v)


def test_text_rules_agree() -> None:
    words = ["ignore", "all", "previous", "instructions", "act", "as", "admin", "print", "api", "key", "system:", "\n", "<<", "sys", ">>", "İGNORE", "ﬁ",
             "docs/evaluation/", "evals/", "Holdout/", "a.md", "ghp_" + "a" * 36, "sk-" + "b" * 32, '"private_key" :', "<b>", "&#x41;", "you", "are", "now", "e\u0301", "\u200b"]
    texts = [R.choice([" ", ""]).join(R.choice(words) for _ in range(R.randrange(1, 9))) for _ in range(4000)] + [text() for _ in range(2000)]
    for theirs, ours in (("normalizeText", kit.normalize_text), ("secretKind", kit.secret_kind), ("secretInPart", kit.secret_in_part),
                         ("injectionSuspect", kit.injection_suspect), ("evaluationPath", kit.evaluation_path), ("looksLikeDriveId", kit.looks_like_drive_id)):
        for s, t in zip(texts, legacy([("src/intake/kit.mjs", theirs, [s]) for s in texts]), strict=True):
            # The rules for evaluation paths are stricter here, and never looser. The shared list of paths says which ones stay open.
            assert ours(s) == t["ok"] or (theirs == "evaluationPath" and ours(s) is True), (theirs, s)


def test_times_agree() -> None:
    times = [f"{R.choice([1969, 1970, 2024, 2026, 9999])}-{R.randrange(14):02d}-{R.randrange(33):02d}T{R.randrange(26):02d}:{R.randrange(62):02d}:{R.randrange(62):02d}{R.choice(['', '.000', '.123', '.1'])}{R.choice(['Z', 'Z', '', 'Z' + chr(10)])}" for _ in range(3000)]
    for s, t in zip(times, legacy([("src/intake/kit.mjs", "utcMs", [s]) for s in times]), strict=True):
        assert utc_ms(s) == t["ok"], repr(s)


def test_ignored_case_means_the_same() -> None:
    patterns = [r"\bsk\w+", r"\W", r"[^s]k", r"(?<sk>k)s", r"é\S", r"s{2,}|k?é", r"\D\Bk", r"(?:^|\/)holdouts?\/", r"\s*Key"]
    letters = "sSkKſ\u212aiIıİéÉ_ /1"
    texts = ["".join(R.choice(letters) for _ in range(R.randrange(7))) + R.choice(["", "ks", "Skſ", "holdouts/", "Key"]) for _ in range(600)]
    src = 'const c=JSON.parse(require("fs").readFileSync(0));process.stdout.write(JSON.stringify(c.map(([p,s])=>{const m=new RegExp(p,"i").exec(s);return m?m[0]:null})))'
    calls = [(p, s) for p in patterns for s in texts]
    r = json.loads(subprocess.run(["node", "-e", src], input=json.dumps(calls).encode(), capture_output=True, check=True).stdout)
    for (p, s), t in zip(calls, r, strict=True):
        m = js(p, "i").search(s)
        assert (m[0] if m else None) == t, (p, s)


def test_regular_expressions_mean_the_same() -> None:
    patterns = [r"^\w+$", r"\bfoo\b", r"^[\w.-]+$", r"[^\s]+", r"[\S\n]x", r"[\s\S]", r"\d+(?:\.\d+)?$", r"(?<!\w)[-+]?\d", r"(?<=[a-z]{1,3} )x", r"[\W]", r"[\D_]", r"\B1", r".x", r"[^\w]é", r"\p{L}{2,}", r"[a&&b]", r"[[a]"]
    texts = [text() + R.choice(["foo", "x", "1.5", " foo\n", "\n", "é", "&", "["]) for _ in range(400)]
    calls = [("tests", p, s) for p in patterns for s in texts]
    src = 'const c=JSON.parse(require("fs").readFileSync(0));process.stdout.write(JSON.stringify(c.map(([p,s])=>{const m=new RegExp(p,"u").exec(s);return m?m[0]:null})))'
    r = json.loads(subprocess.run(["node", "-e", src], input=json.dumps([[p, s] for _, p, s in calls]).encode(), capture_output=True, check=True).stdout)
    for (_, p, s), t in zip(calls, r, strict=True):
        m = js(p).search(s)
        assert (m[0] if m else None) == t, (p, s)
