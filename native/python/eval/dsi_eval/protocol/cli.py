"""Commands of the evaluation protocol.

    python3 -m dsi_eval.protocol build         write the generated suite files
    python3 -m dsi_eval.protocol answers DIR   write the expected answers to a folder outside this checkout
    python3 -m dsi_eval.protocol verify        rebuild the suite and check files, schemas, rules and repair oracles

`verify` ends with 0 only when every check ran and held. When the repair oracles could not run it ends with the exit
code of `unavailable`, because a check that did not run is not a pass.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..core.canonical import sha256
from ..core.errors import EXIT, ROOT
from ..core.schema import Schemas
from .exec import run_trusted_repair
from .suite import ARTIFACTS, manifest_problems, render, suite
from .values import DATA, read

USAGE = "usage: python3 -m dsi_eval.protocol build | answers DIR | verify"
_DOCUMENTS = ("manifest", "tasks", "answers")


@dataclass
class Checked:
    """`unrun` names checks that could not run here. They are neither passed nor failed."""

    problems: list[str] = field(default_factory=list)
    unrun: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def _schemas() -> Schemas:
    found = Schemas()
    for name in _DOCUMENTS:
        found.add(name, read(f"schemas/{name}.v1.schema.json"))
    return found


def schema_problems(kind: str, document: Any) -> list[str]:
    """Schema problems of a generated document: "manifest", "tasks" or "answers"."""
    return [f"{kind} {at or '/'}: {keyword}" for at, keyword in _schemas().errors(kind, document)]


def repair_oracle_problems(answers: Mapping[str, Any], tasks: Mapping[str, Any]) -> Checked:
    """Broken code must fail every f2p test and pass every p2p test; the reference must pass all."""
    found = Checked()
    files_of = {t["id"]: t["input"].get("files") for t in tasks["tasks"]}
    for a in answers["answers"]:
        if a["type"] != "repair":
            continue
        spec = {**a, "files": files_of[a["id"]]}
        before, after = run_trusted_repair(spec, {}), run_trusted_repair(spec, a["reference"])
        if before["status"] != "run" or after["status"] != "run":
            found.unrun.append(f"{a['id']}: repair oracle needs Node")
            continue
        found.problems += [f"{a['id']}: f2p test {name} already passes" for name, passed in before["f2p"].items() if passed]
        if before["regressed"]:
            found.problems.append(f"{a['id']}: p2p fails before the change: {'; '.join(f for f in before['failures'] if f.startswith('p2p'))}")
        if not after["resolved"]:
            found.problems.append(f"{a['id']}: reference fails: {'; '.join(after['failures'])}")
    return found


def verify() -> Checked:
    s, problems = suite(), []
    for kind, file in ARTIFACTS.items():
        path = DATA / file
        if not path.is_file() or path.read_bytes() != render(getattr(s, kind)).encode():
            problems.append(f"{file}: differs from a fresh build")
    for kind in _DOCUMENTS:
        problems += schema_problems(kind, getattr(s, kind))
    problems += manifest_problems(s.manifest)
    repairs = repair_oracle_problems(s.answers, s.tasks)
    return Checked(problems + repairs.problems, repairs.unrun)


def _build() -> int:
    for kind, file in ARTIFACTS.items():
        text = render(getattr(suite(), kind))
        (DATA / file).parent.mkdir(parents=True, exist_ok=True)
        (DATA / file).write_bytes(text.encode())
        print(f"{sha256(text)}  {file}")
    return EXIT["ok"]


def _answers(folder: Path) -> int:
    # resolve() follows links, so a link outside the checkout cannot lead back into it.
    folder = folder.resolve()
    if folder == ROOT or ROOT in folder.parents:
        print("answers: give a directory outside this checkout", file=sys.stderr)
        return EXIT["usage"]
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = os.open(folder / "answers.v1.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(target, "wb") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(render(suite().answers).encode())
    print("answers.v1.json written; keep it out of every index, corpus and training set")
    return EXIT["ok"]


def _verify() -> int:
    found = verify()
    for line in (*found.problems, *found.unrun):
        print(line, file=sys.stderr)
    if found.problems:
        print(f"FAILED: {len(found.problems)} problem(s), {len(found.unrun)} check(s) not run")
        return EXIT["failed"]
    cases = len(suite().manifest["slots"])
    if found.unrun:
        print(f"INCOMPLETE: {cases} cases reproduced, {len(found.unrun)} repair oracle(s) not run")
        return EXIT["unavailable"]
    print(f"OK: {cases} cases reproduced, oracles hold")
    return EXIT["ok"]


def main(argv: Sequence[str]) -> int:
    if list(argv) == ["build"]:
        return _build()
    if len(argv) == 2 and argv[0] == "answers" and argv[1]:
        return _answers(Path(argv[1]))
    if list(argv) == ["verify"]:
        return _verify()
    print(USAGE, file=sys.stderr)
    return EXIT["usage"]
