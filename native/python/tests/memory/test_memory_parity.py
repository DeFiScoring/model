"""Engineering memory against the legacy implementation, on generated operations and damaged input."""

from __future__ import annotations

import json
import random
import subprocess
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from legacy import ROOT, legacy, needs_legacy
from memory.legacy_memory import in_legacy, in_python, stored
from memory.memory_support import ENV, FP, REPO, attempt, hexa, repair, submission
from samples import sample

from dsi_intelligence.memory._text import covers
from dsi_intelligence.memory.fingerprint import normalize_message
from dsi_intelligence.memory.history import _ids_in, files_of

pytestmark = needs_legacy
ODD = [
    None, True, False, 0, 1, -1, 1.5, "", " ", "x", "exp.a", "attempt.a", "doc.a", "null", "a" * 64, "A" * 64, "a" * 64 + "\n", "b" * 40, "a" * 2001, "\U0001f600" * 1000,
    "\U0001f600" * 1001, "\u00a0", "\ufeff", "exp.a\n", "exp.ä", "2026-02-30T00:00:00Z", "2030-01-01T00:00:00Z", [], {}, [None], ["x"], ["a" * 64], ["x"] * 65,
    {"gold": 1}, {"GOLD": 1}, {"id": "x", "text": "y"}, "AKIA" + "A" * 16, "ghp_" + "a" * 36,
]


def message(r: random.Random) -> str:
    parts = [
        "at ", "2026-01-01T10:00:00Z", "2026-01-01T10:00:00.123", "0xABCdef", "0x", "deadbeef" * 3, "/home/a/b.mjs:12:3", "C:\\x\\y.ts:9", "file:///a/b c", "\\\\srv\\a", "12.5",
        "3ms", ":44", ":4:5", "\x1b[31m", "[0;1m", "\t", "\u00a0", "\u2028", "\n", "é", "\U0001f600", "\u0665", "ſ", "K", "a1", "_9", "0xſ", "-", ".", "(", "\u200b", "//", "/..",
    ]
    return "".join(r.choice(parts) for _ in range(r.randrange(1, 12)))


def test_messages_and_fingerprints_are_equal() -> None:
    r = random.Random(11)
    texts = [message(r) for _ in range(3000)] + ["\U0001f600" * 1500, "a" + "\U0001f600" * 1500, "x" * 1999 + "\U0001f600 9"]
    for t, got in zip(texts, legacy([("src/memory/fingerprint.mjs", "normalizeMessage", [t]) for t in texts]), strict=True):
        assert normalize_message(t) == got["ok"], repr(t)


def test_covers_and_named_files_are_equal() -> None:
    r = random.Random(12)
    name = lambda: "".join(r.choice(["a", "/", "b", ".", "é", "\U0001f600", "a/"]) for _ in range(r.randrange(5)))
    pairs = [(name(), name()) for _ in range(3000)]
    pairs += [(a, a + b) for a, b in pairs[:1000]]
    for (a, b), got in zip(pairs, legacy([("src/planning/text.mjs", "covers", [a, b]) for a, b in pairs]), strict=True):
        assert covers(a, b) == got["ok"], (a, b)
    argv = [["./a.js", "a.mjs", "a.cts", "x.rs\n", "é.py", "-a.go", "a b.py", "../x.sol", "a.mpy", "./././a.go", "a.jſ"]]
    assert files_of(argv[0]) == legacy([("src/memory/history.mjs", "filesOf", argv)])[0]["ok"]


def places(v: Any, at: tuple = ()) -> list[tuple]:
    out = [at] if at else []
    for k, x in v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ():
        out += places(x, (*at, k))
    return out


def damage(r: random.Random, v: Any) -> Any:
    v = deepcopy(v)
    for _ in range(r.choice([1, 1, 2])):
        *way, last = r.choice(places(v))
        parent = v
        for k in way:
            parent = parent[k]
        how = r.randrange(5)
        if how == 0:
            del parent[last]
        elif how == 1 and isinstance(parent, dict):
            parent["extra"] = r.choice(ODD)
        else:
            parent[last] = deepcopy(r.choice(ODD))
        if not places(v):
            break
    return v


def coerced(v: Any) -> bool:
    """The legacy patterns turned a value into text before they looked at it, so null passed as the ID "null" and ["x"] as "x"."""
    text_of = lambda x: "null" if x is None else str(x).lower() if isinstance(x, bool) else text_of(x[0]) if isinstance(x, list) and len(x) == 1 else x
    b = v.get("body", v)
    cause, test = b.get("cause") or {}, b.get("test") or {}
    named = [v.get("task_id"), v.get("fingerprint"), v.get("pre_fix_sha"), v.get("patch_digest"), v.get("receipt_digest"), (v.get("proposed_by") or {}).get("id")]
    named += [b.get(k) for k in ("fingerprint", "pre_fix_sha", "post_fix_sha", "patch_digest", "fixture_digest", "subject_digest")]
    named += [cause.get("id"), test.get("check_id"), v.get("supersedes"), *(b.get("failed_attempts") or [])]
    return any(not isinstance(x, str) and isinstance(text_of(x), str) for x in named)


def decision_and_finding() -> list[dict[str, Any]]:
    document = {
        "schema": "dsi.citation.v1", "kind": "document", "source_id": f"src_{'1' * 32}", "revision": "rev_1", "object_digest": "1" * 64, "text_digest": "2" * 64,
        "locator": {"start_char": 0, "end_char": 9},
    }
    d = {"statement": "S.", "rationale": "R.", "rejected_options": [{"option": "o", "reason": "r"}], "citations": [sample("citation"), document]}
    f = {"statement": "S.", "subject_digest": hexa("s"), "severity": "low", "resolution": "fixed", "citations": [sample("citation")]}
    return [{**repair("exp.d"), "kind": "decision", "body": d}, {**repair("exp.f"), "kind": "review_finding", "body": f}]


def test_the_same_entries_are_accepted_and_refused(tmp_path: Path) -> None:
    r = random.Random(13)
    valid = [("checkAttempt", attempt()), *(("checkExperience", x) for x in (repair(body={"failed_attempts": ["attempt.a"]}), *decision_and_finding()))]
    ops = [["exclusion", {"version": "1", "ids": ["doc.a"]}], *([n, x] for n, x in valid)]
    ops += [[name, damage(r, x)] for name, x in valid for _ in range(1500)]
    ours, theirs = in_python(tmp_path / "py", ops), in_legacy(tmp_path / "js", ops)
    accepted = stricter = 0
    for op, a, b in zip(ops, ours, theirs, strict=True):
        if a != b:
            assert a == {"error": "refused:memory_malformed"} and b == {"ok": "ok"} and coerced(op[1]), (op, a, b)
            stricter += 1
        accepted += "ok" in a
    assert accepted > 100 and stricter < 200


def scenario(r: random.Random, n: int) -> list[list[Any]]:
    """Attempts, entries that build on each other, reverts, withdrawals and questions in a random order."""
    ops: list[list[Any]] = []
    tried: list[str] = []
    known: list[dict[str, Any]] = []
    day = lambda: f"2026-{r.randrange(1, 4):02d}-{r.randrange(1, 28):02d}T00:00:00Z"
    sequence = 1
    for i in range(n):
        ids = [x["id"] for x in known]
        some = lambda of, most=2: r.sample(of, min(len(of), r.randrange(most + 1)))
        kind = r.choice(["attempt", "attempt", "entry", "entry", "entry", "again", "revert", "withdraw", "state", "reopen", "clock", "exclusion"])
        if kind == "attempt":
            a = attempt(f"attempt.n{i}", task_id=f"task.t{r.randrange(4)}", parents=some(["doc.a", "doc.b", *ids]), patch_digest=r.choice([None, hexa(f"patch exp.n{i - 1}")]), recorded_at=day())
            tried.append(a["id"])
            ops.append(["recordAttempt", a])
        elif kind == "entry":
            parents = some(["doc.a", "doc.b", "doc.\U0001f600", "doc.\uffff", *ids, *(f"memory:{x}" for x in ids)], 3)
            body = {"failed_attempts": some(tried), "cause": {"id": f"cause.c{r.randrange(3)}", "text": "Why \U0001f600."}}
            x = repair(f"exp.n{i}", body, task_id=f"task.t{r.randrange(4)}", parents=parents, supersedes=r.choice([None, None, *ids]), scope=[r.choice(["src/", "src/a.mjs", "docs"])])
            if r.random() < 0.3:
                x = {**x, "kind": "decision", "body": decision_and_finding()[0]["body"], "parents": [*parents, "doc.c"]}
            known.append(x)
            ops.append(["admit", submission(x, at=r.choice(["2026-01-10T00:00:00Z", "2026-02-20T00:00:00Z"]))])
        elif kind == "again" and known:
            x = deepcopy(r.choice(known))
            x["scope"] = r.choice([x["scope"], ["other"]])
            ops.append(["admit", submission(x)])
        elif kind == "revert" and known:
            ops.append(["revert", {"id": r.choice([*ids, "exp.none"]), "reverted_by": "a" * 40, "reason": "Undone.", "at": day()}])
        elif kind == "withdraw" and r.random() < 0.5:
            one = r.choice(["doc.a", f"attempt.n{i - 1}", f"exp.n{i - 1}", f"task:task.t{r.randrange(9)}", hexa(f"pre exp.n{i - 1}", 40).upper(), " doc.b\u00a0"])
            ops.append(["withdraw", {"input": one, "reason": "Wrong.", "at": day()}])
        elif kind == "state" and r.random() < 0.4:
            sequence += r.choice([-1, 1, 1])
            ops.append(["state", {"sequence": sequence, "withdrawn": some(["doc.c", "doc.b"], 1)}])
        elif kind == "exclusion" and r.random() < 0.3:
            ops.append(["exclusion", {"version": "x", "ids": some(["task.t1", *ids])}])
        elif kind in ("reopen", "clock"):
            ops.append([kind, day() if kind == "clock" else None])
        about = {"as_of": day(), "repo": REPO}
        replay = {"replay": {"task_id": f"task.t{r.randrange(4)}", "base_sha": hexa(f"pre exp.n{r.randrange(n)}", 40)}} if r.random() < 0.4 else {}
        ops += [
            ["lookup", {**about, **replay, "environment": r.choice([ENV, {}])}], ["entries", {"as_of": day()}], ["attempts", {"fingerprint": FP, "as_of": day(), **replay}],
            ["advice", {**about, **replay, "paths": r.choice([None, ["src/a.mjs"], ["docs/x"]])}],
            ["checkPlan", {"plan_id": "plan.a", "memory_ids": [*ids[-3:], "exp.none"], "as_of": day()}],
        ]
    return ops


@pytest.mark.parametrize("seed", range(12))
def test_the_same_operations_give_the_same_answers_and_the_same_bytes(tmp_path: Path, seed: int) -> None:
    ops = scenario(random.Random(seed), 40)
    ours, theirs = in_python(tmp_path / "py", ops), in_legacy(tmp_path / "js", ops)
    if seed == 8:
        [direct] = [i for i, (name, args) in enumerate(ops) if name == "withdraw" and args["input"] == "exp.n35"]
        # The old impact map marked descendants only. A directly withdrawn live memory must also be invalidated.
        assert theirs[direct] == {"ok": {"purge": [], "invalidate": [], "stale": [], "known": True}}
        theirs[direct] = {"ok": {"purge": [], "invalidate": ["memory:exp.n35"], "stale": [], "known": True}}
    for i, (op, a, b) in enumerate(zip(ops, ours, theirs, strict=True)):
        assert a == b, (i, op)
    assert stored(tmp_path / "py") == stored(tmp_path / "js") and len(stored(tmp_path / "py")) == 4


@pytest.mark.parametrize("seed", range(20, 24))
def test_one_store_is_used_by_both_implementations_in_turn(tmp_path: Path, seed: int) -> None:
    ops = [op for op in scenario(random.Random(seed), 40) if op[0] not in ("state", "exclusion", "clock")]
    alone, shared, size = [], [], len(ops) // 4
    for i in range(4):
        part = ops[i * size : (i + 1) * size]
        alone += in_legacy(tmp_path / "js", part)
        shared += (in_python if i % 2 == seed % 2 else in_legacy)(tmp_path / "both", part)
    assert shared == alone and stored(tmp_path / "both") == stored(tmp_path / "js")


def test_a_store_with_very_large_and_very_small_numbers_opens_in_both(tmp_path: Path) -> None:
    ops = [["recordAttempt", attempt(environment={"a": 1e20, "b": 2.0**53, "c": 1e-7, "d": 1e300, "e": -0.0})], ["attempts", {"fingerprint": FP, "as_of": "2026-02-01T00:00:00Z"}]]
    for first, then in ((in_python, in_legacy), (in_legacy, in_python)):
        base = tmp_path / first.__name__
        assert first(base, ops)[1] == then(base, ops[1:])[0] and len(then(base, ops[1:])[0]["ok"]) == 1
    assert stored(tmp_path / "in_python") == stored(tmp_path / "in_legacy")


def test_revert_messages_are_read_alike() -> None:
    """The legacy reader is private, so its two patterns are taken from its source text."""
    r = random.Random(14)
    parts = [
        "This reverts commit ", "This reverts commits ", "THIS REVERTS COMMIT ", "Thiſ reverts commit ", "\n", "\r", "\u2028", "\u0085", "a" * 40, "ABCDEF1", "abc", "f" * 41,
        ", reversing\n", " REVERSING ", "revertſing", "é", " and ", "_", "1234567", ".",
    ]
    texts = ["".join(r.choice(parts) for _ in range(r.randrange(1, 10))) for _ in range(3000)]
    script = (
        "import { readFileSync } from 'node:fs'; const src = readFileSync(process.argv[1], 'utf8');"
        "const line = (s) => src.split('\\n').find((l) => l.startsWith(s));"
        "const idsIn = new Function(line('const REVERTS') + ';' + line('const idsIn') + '; return idsIn')();"
        "process.stdout.write(JSON.stringify(JSON.parse(readFileSync(0, 'utf8')).map((t) => idsIn(t).map((x) => x.ids))));"
    )

    run = ["node", "--input-type=module", "-e", script, f"{ROOT}/src/memory/history.mjs"]
    theirs = json.loads(subprocess.run(run, input=json.dumps(texts).encode(), capture_output=True, check=True).stdout)
    assert [_ids_in(t) for t in texts] == theirs and sum(map(bool, theirs)) > 500
