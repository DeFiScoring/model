"""Measure batching on the released Rust exact-unit example using checked synthetic outputs."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from random import Random

from dsi_eval.benchmarks.measure import Work, compare, measure
from dsi_eval.core.canonical import pretty, seal, sha256


def fixture(seed: int, cases: int) -> tuple[bytes, bytes]:
    """Positive six-decimal amounts with an independently computed floor at three decimals."""
    rng = Random(seed)  # noqa: S311 - public fixture
    inputs, expected = [], []
    for _ in range(cases):
        units = rng.randrange(1, 10**12)
        amount = f"{units // 10**6}.{units % 10**6:06d}".rstrip("0").rstrip(".")
        inputs.append(["units", {"text": amount, "from": 6, "to": 3, "direction": "floor"}])
        expected.append([str(units), amount, str(units // 1000)])

    def lines(rows: list) -> bytes:
        return b"".join(json.dumps(row, separators=(",", ":"), ensure_ascii=True).encode() + b"\n" for row in rows)

    return lines(inputs), lines(expected)


def worker(path: Path, pin: str, strategy: str) -> None:
    if not path.is_absolute() or binary_digest(path) != pin:
        raise ValueError("wrong_lending_trace")
    data = sys.stdin.buffer.read(1_048_577)
    if not data or len(data) > 1_048_576:
        raise ValueError("fixture_size")
    batches = [data] if strategy == "batch" else data.splitlines(keepends=True)
    for batch in batches:
        result = subprocess.run([str(path)], input=batch, capture_output=True, check=True, timeout=5)
        sys.stdout.buffer.write(result.stdout)


def binary_digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def bench(path: Path, pin: str, *, seed: int, cases: int, runs: int) -> dict:
    if not path.is_absolute() or binary_digest(path) != pin:
        raise ValueError("wrong_lending_trace")
    if not 1 <= cases <= 128 or not 1 <= runs <= 20:
        raise ValueError("fixture_size")
    requests, answers = fixture(seed, cases)
    expectation = sha256(answers)
    measurements = {}
    for mode in ("single", "batch"):
        argv = (sys.executable, "-m", "tests.benchmarks.tool_load", "--worker", mode, "--sha256", pin, str(path))
        observed = measure(Work(mode, argv, requests), runs=runs, timeout_s=30, loads=(1, 2, 4, 8))
        if binary_digest(path) != pin or any(row["output_digest"] != expectation for row in observed["rows"]):
            raise ValueError("lending_trace_output_changed")
        measurements[mode] = observed
    return seal(
        {
            "synthetic": True,
            "mode": "native_exact_unit_conversion",
            "seed": seed,
            "fixture_cases_per_process": cases,
            "rust_binary_sha256": pin,
            "expected_output_sha256": expectation,
            "measurements": measurements,
            "comparison": compare(measurements["single"], measurements["batch"]),
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=("single", "batch"))
    parser.add_argument("--seed", type=int, default=299)
    parser.add_argument("--cases", type=int, default=32)
    parser.add_argument("--runs", type=int, default=7)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("program", type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args.program, args.sha256, args.worker)
    else:
        sys.stdout.write(pretty(bench(args.program, args.sha256, seed=args.seed, cases=args.cases, runs=args.runs)))


if __name__ == "__main__":
    main()
