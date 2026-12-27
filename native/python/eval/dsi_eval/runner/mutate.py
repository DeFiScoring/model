"""Do the tests of the evaluation code fail when that code is wrong?

    python3 -m dsi_eval.runner.mutate [--per-file N] [--seed TEXT] [PATH_PART ...]

Makes one small change at a time in a temporary copy and runs the tests of that file. A survivor is a missing test or a
change without effect; a person decides which. The sample is seeded, so a report can be repeated.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import shutil
import signal as signals
import subprocess
import sys
import tempfile
import tokenize
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.canonical import order, pretty, seal
from ..core.errors import ROOT
from ..core.prng import Rng

Json = dict[str, Any]
HERE = "native/python/eval"
TIMEOUT_S = 120.0
_R, _L = "dsi_eval/runner", "dsi_eval/learning"
#: A file and the test modules that have to notice a fault in it. Paths are relative to native/python/eval.
TARGETS: Mapping[str, tuple[str, ...]] = {
    f"{_R}/run.py": ("tests/runner/test_run.py", "tests/runner/test_arms.py"),
    f"{_R}/arms.py": ("tests/runner/test_run.py", "tests/runner/test_arms.py"),
    f"{_R}/members.py": ("tests/runner/test_arms.py",),
    f"{_R}/process.py": ("tests/runner/test_arms.py",),
    f"{_R}/score.py": ("tests/runner/test_score.py", "tests/runner/test_report.py"),
    f"{_R}/report.py": ("tests/runner/test_report.py",),
    f"{_R}/measures.py": ("tests/runner/test_measures.py",),
    f"{_R}/role_suite.py": ("tests/runner/test_roles.py",),
    f"{_R}/workflows.py": ("tests/runner/test_workflows.py",),
    f"{_R}/regression.py": ("tests/runner/test_regression.py",),
    f"{_R}/external/scoring.py": ("tests/runner/test_external.py",),
    f"{_R}/external/detector.py": ("tests/runner/test_external.py",),
    f"{_L}/rights.py": ("tests/learning/test_learning.py",),
    f"{_L}/experiment.py": ("tests/learning/test_learning.py",),
    f"{_L}/curriculum.py": ("tests/learning/test_learning.py",),
    f"{_L}/lifecycle.py": ("tests/learning/test_learning.py",),
}
_SWAPS = (("<", "<="), (">", ">="), ("==", "!="), ("and", "or"), ("+", "-"), ("min", "max"), ("True", "False"), ("all", "any"))
_TO = {**dict(_SWAPS), **{b: a for a, b in _SWAPS}, "*": "/"}
_DATA = ("evaluation", "contracts", "migration", "src", "test", "docs", "tools", "package.json")


@dataclass(frozen=True)
class Mutant:
    at: int  # offset in the text
    line: int
    old: str
    new: str

    def apply(self, text: str) -> str:
        return text[: self.at] + self.new + text[self.at + len(self.old) :]


def mutants(text: str) -> list[Mutant]:
    """Changes of single tokens. The tokenizer keeps strings and comments apart, so a change never lands in prose."""
    starts = [0]
    for line in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    tokens = [t for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type in (tokenize.OP, tokenize.NAME)]
    out = []
    for before, token in zip([None, *tokens], tokens, strict=False):
        new = _TO.get(token.string)
        if new is None or (before is not None and before.string in (".", "import")):  # a method of that name is another thing
            continue
        # `*` and `+` also mark arguments and signs. Only a value on the left makes them an operation.
        if token.string in ("*", "+", "-") and (before is None or before.end != (token.start[0], token.start[1] - 1) or before.string in _NO_VALUE):
            continue
        out.append(Mutant(starts[token.start[0] - 1] + token.start[1], token.start[0], token.string, new))
    return out


_NO_VALUE = frozenset("( [ { , = return in and or not if else + - * / : lambda".split())


def _module(path: str) -> str:
    return path.removesuffix(".py").replace("/", ".")


def run_tests(folder: Path, tests: Sequence[str], timeout_s: float = TIMEOUT_S) -> str:
    """killed, timed_out or survived. The first failure ends the run."""
    argv = [sys.executable, "-B", "-m", "unittest", "-f", *map(_module, tests)]
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONHASHSEED": "0"}
    process = subprocess.Popen(argv, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        return "survived" if process.wait(timeout_s) == 0 else "killed"
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signals.SIGKILL)
        process.wait()
        return "timed_out"


@contextlib.contextmanager
def copied() -> Iterator[Path]:
    """A copy of the evaluator beside links to the data that it reads. The checkout is never changed."""
    with tempfile.TemporaryDirectory(prefix="dsi-mutate-") as made:
        root = Path(made)
        for name in _DATA:
            if (ROOT / name).exists():
                (root / name).symlink_to(ROOT / name)
        if (ROOT / "node_modules").is_dir():
            (root / "node_modules").symlink_to(ROOT / "node_modules")
        shutil.copytree(ROOT / HERE, root / HERE, ignore=shutil.ignore_patterns("__pycache__", ".*_cache"))
        yield root / HERE


def mutate(*, per_file: int = 8, seed: str = "mutation/1", only: Sequence[str] = (), targets: Mapping[str, tuple[str, ...]] = TARGETS) -> Json:
    chosen = {f: tests for f, tests in targets.items() if not only or any(o in f for o in only)}
    results = []
    with copied() as folder:
        for path, tests in chosen.items():
            file = folder / path
            text = file.read_text("utf-8")
            for m in Rng(f"{seed}:{path}").shuffle(mutants(text))[:per_file]:
                file.write_text(m.apply(text), "utf-8")
                results.append({"file": path, "line": m.line, "change": f"{m.old} to {m.new}", "result": run_tests(folder, tests)})
            file.write_text(text, "utf-8")
        # Unchanged code has to pass in the same copy. Otherwise every kill is meaningless.
        failing = [t for t in dict.fromkeys(t for tests in chosen.values() for t in tests) if run_tests(folder, [t]) != "survived"]

    def count(result: str) -> int:
        return sum(r["result"] == result for r in results)

    code = ",".join(hashlib.sha256((ROOT / HERE / f).read_bytes()).hexdigest() for f in chosen)
    return seal(
        {
            "schema": "dsi.mutation-report/1",
            "seed": seed,
            "per_file": per_file,
            "code_digest": hashlib.sha256(code.encode()).hexdigest(),
            "mutants": len(results),
            "killed": count("killed"),
            "timed_out": count("timed_out"),
            "survived": count("survived"),
            "baseline_passes": bool(chosen) and not failing,
            "baseline_failures": sorted(failing, key=order),
            "survivors": sorted((r for r in results if r["result"] == "survived"), key=lambda r: order(f"{r['file']}:{r['line']}:{r['change']}")),
        }
    )


def main(argv: Sequence[str]) -> int:
    args = list(argv)

    def take(name: str, default: str) -> str:
        if name not in args:
            return default
        at = args.index(name)
        value = args[at + 1]
        del args[at : at + 2]
        return value

    report = mutate(per_file=int(take("--per-file", "8")), seed=take("--seed", "mutation/1"), only=args)
    print(pretty(report), end="")
    return 0 if report["baseline_passes"] else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
