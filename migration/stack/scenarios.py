"""End-to-end scenarios through an installed `dsi`. Expected results are written by hand.

A scenario of report.SCENARIOS that is not here yet is named as missing in every report, and the rehearsal cannot pass.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "contracts/clients/python"))

from combine import git  # noqa: E402
from report import SCENARIOS  # noqa: E402

Scenario = Callable[[Path, Path], None]


class Wrong(Exception):
    """A result that is not the expected one."""


def expect(found: Any, wanted: Any) -> None:
    if found != wanted:
        raise Wrong(f"found {found!r}, expected {wanted!r}")


def commit(repo: Path, files: Mapping[str, str]) -> str:
    if not repo.exists():
        repo.mkdir(parents=True)
        git(repo, "init", "--quiet")
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--message", "x")
    return git(repo, "rev-parse", "HEAD")


def dsi(program: Path, cwd: Path, *args: str) -> tuple[int, str]:
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "DSI_HOME": str(cwd / "private"), "LANG": "C.UTF-8"}
    done = subprocess.run([str(program), *args], cwd=cwd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    return done.returncode, done.stdout


def changed_upstream(program: Path, work: Path) -> None:
    website, checkout = work / "website", work / "checkout"
    old = commit(website, {"a.js": "export const a = 1;\n", "b.js": "export const b = 1;\n"})
    present = {p: {"presence": "present", "blob": git(website, "rev-parse", f"{old}:{p}")} for p in ("a.js", "b.js")}
    capabilities = [{"id": "INT-001", "artifacts": ["a.js"], "consumers": [9]}, {"id": "INT-002", "artifacts": ["b.js"], "consumers": [10]}]
    lock = {"schema": "dsi.compat-lock.v1", "product": {"commit": old}, "artifacts": present, "capabilities": capabilities, "related": []}
    commit(checkout, {"contracts/ownership.v1.json": "{}", "compat/website.lock.json": json.dumps(lock)})
    drift = ("compat", "drift", "--website", str(website), "--rev")
    code, text = dsi(program, checkout, *drift, old)
    expect((code, json.loads(text)["changes"]), (0, []))
    code, text = dsi(program, checkout, *drift, commit(website, {"a.js": "export const a = 2;\n"}))
    found = json.loads(text)
    expect((code, found["changes"], found["capabilities"], found["consumers"]), (4, [{"path": "a.js", "change": "modified"}], ["INT-001"], [9]))


RUN: dict[str, Scenario] = {SCENARIOS[8]: changed_upstream}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--dsi", type=Path, required=True)
    program = parser.parse_args().dsi.resolve()
    failed = False
    for name, scenario in RUN.items():
        with tempfile.TemporaryDirectory() as folder:
            try:
                scenario(program, Path(folder))
                passed = True
            except (Wrong, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                passed = False
                print(f"{type(error).__name__}: {error}")
        failed |= not passed
        print(json.dumps({"scenario": name, "passed": passed}))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
