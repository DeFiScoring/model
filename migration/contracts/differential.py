"""Compares the Rust contracts with the frozen JavaScript version on inputs that no vector lists.

    python3 migration/contracts/differential.py --legacy CHECKOUT --rust PEER [--count N] [--seed N]

Every field of every sample is removed and replaced by other values, and random documents are read, sorted and digested.
"""

import argparse
import copy
import json
import random
import struct
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "oracle"), str(HERE / "clients" / "python")]
import dsi_wire as wire  # noqa: E402
from legacy import LegacyError, Oracle, call  # noqa: E402

VALUES: list[Any] = [
    None, True, 0, -1, 1.5, 2, 1 << 40, "", "x", "dsi.task.v1", "2026-02-30T00:00:00Z", "2030-01-01T00:00:00Z", "a" * 64, "b" * 40, "a/../b", "src/", "src/*",
    "model", "human", "admitted", "untrusted", "write", "expired", "failed", "git", "document", [], ["x"], ["a.b", "a.b"], [None], {}, {"x": 1},
]  # fmt: skip
CHARS = ['"', "\\", "/", "\b", "\n", "\x00", "\x1f", "\x7f", "\u0080", "\u2028", "\ud7ff", "\ue000", "\uffff", "\U00010000", "\U0001f680", "a", "b", "Z", "0", "1", "9", " "]


def places(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    yield path
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, item in items:
        yield from places(item, (*path, key))


def mutations(value: Any) -> Iterator[Any]:
    for path in places(value):
        for new in [..., *VALUES]:
            if not path:
                if new is not ...:
                    yield new
                continue
            out = copy.deepcopy(value)
            at = out
            for key in path[:-1]:
                at = at[key]
            if new is ...:
                del at[path[-1]]
            else:
                at[path[-1]] = copy.deepcopy(new)
            yield out


def pairs(value: Any, rng: random.Random, count: int) -> Iterator[Any]:
    """Two changes at once, because a rule can depend on two fields."""
    paths = [p for p in places(value) if p]
    for _ in range(count):
        out = copy.deepcopy(value)
        for path in rng.sample(paths, 2):
            at = out
            try:
                for key in path[:-1]:
                    at = at[key]
                at[path[-1]] = copy.deepcopy(rng.choice(VALUES))
            except (KeyError, IndexError, TypeError):
                pass
        yield out


def number(rng: random.Random) -> str:
    kind = rng.randrange(6)
    if kind == 5:
        # Here two shortest texts are often equally near to the double, and the languages have to choose the same one.
        return repr(rng.randint(2**30, 2**50) / rng.choice([2, 4, 8, 16, 100, 1000]))
    if kind == 0:
        return str(rng.randint(-(2**53) + 1, 2**53 - 1))
    if kind == 1:
        return f"{rng.randint(-999, 999)}.{rng.randint(0, 999999)}"
    if kind == 2:
        return f"{rng.randint(1, 9)}.{rng.randint(0, 99)}e{rng.randint(-330, 308)}"
    if kind == 3:
        return str(rng.randint(-(10**25), 10**25))
    value: float = struct.unpack("<d", rng.randbytes(8))[0]
    return repr(value) if value - value == 0 else "0"


def document(rng: random.Random, depth: int = 0) -> str:
    kind = rng.randrange(8 if depth < 4 else 5)
    if kind == 0:
        return rng.choice(["null", "true", "false"])
    if kind <= 2:
        return number(rng)
    if kind <= 4:
        return json.dumps("".join(rng.choices(CHARS, k=rng.randrange(6))), ensure_ascii=rng.random() < 0.5)
    parts = [document(rng, depth + 1) for _ in range(rng.randrange(5))]
    if kind == 5:
        return "[" + " , ".join(parts) + "]"
    names = [json.dumps("".join(rng.choices(CHARS, k=rng.randrange(4)))) for _ in parts]
    return "{" + ",".join(f"{n}: {p}" for n, p in zip(names, parts, strict=True)) + "}"


def ask_rust(peer: Path, calls: list[tuple[str, Any]]) -> list[Any]:
    """One stream with all requests. An error comes back as its code."""
    lines = []
    for i, (command, value) in enumerate(calls):
        message = {
            "schema": "dsi.process-request.v1", "id": f"r.{i}", "command": command, "revision": None,
            "input": value, "input_digest": wire.digest(value), "deadline_ms": 60_000,
        }  # fmt: skip
        lines.append(wire.canonical(message) + "\n")
    done = subprocess.run([str(peer), "serve"], input="".join(lines).encode(), stdout=subprocess.PIPE, check=True, timeout=300)
    answers = [wire.parse(line) for line in done.stdout.splitlines()]
    if len(answers) != len(calls) or not all(wire.is_message("process-response", a) for a in answers):
        raise SystemExit("the Rust peer did not answer every request")
    return [a["error"]["code"] if a["error"] else a["output"] for a in answers]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--rust", type=Path, required=True)
    parser.add_argument("--count", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    oracle, rng = Oracle(args.legacy.resolve()), random.Random(args.seed)
    wrong = 0

    samples = json.loads((HERE / "vectors/contracts.v1.json").read_bytes())["samples"]
    values = [(name, v) for name, sample in samples.items() for v in [*mutations(sample), *pairs(sample, rng, args.count // 5)]]
    old = oracle.ask([call("src/contracts/index.mjs", "problems", n, v) for n, v in values])
    new = ask_rust(args.rust, [("contract.problems", {"contract": n, "value": v}) for n, v in values])
    for (name, value), a, b in zip(values, old, new, strict=True):
        if a != b:
            wrong += 1
            if wrong <= 20:
                print(f"differs: {name}: legacy {a}, rust {b}: {json.dumps(value)[:300]}")
    print(f"contracts: {len(values)} values, {sum(not a for a in old)} of them valid, {wrong} differ")

    texts = [document(rng) for _ in range(args.count)]
    module = "src/lib/canonical.mjs"
    said = oracle.ask([call(module, f, {"$json": t}) for t in texts for f in ("canonical", "digest", "pretty")])
    new = ask_rust(args.rust, [("legacy.digest", {"text": t}) for t in texts])
    differ = 0
    for i, (text, b) in enumerate(zip(texts, new, strict=True)):
        a = said[3 * i : 3 * i + 3]
        if a != b and not (isinstance(a[0], LegacyError) and isinstance(b, str)):
            differ += 1
            if differ <= 20:
                print(f"differs: {text[:200]!r}: legacy {str(a)[:200]}, rust {str(b)[:200]}")
    print(f"documents: {len(texts)}, {differ} differ")
    return 1 if wrong or differ else 0


if __name__ == "__main__":
    sys.exit(main())
