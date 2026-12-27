"""The whole runtime as a separate process: every command the native CLI forwards, over the shared process protocol."""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import Repo
from legacy import ROOT, needs_legacy

from dsi_intelligence.core.canonical import canonical
from dsi_intelligence.core.wire import call

AT = "2026-06-01T00:00:00Z"
FORWARDED = ("ask", "intake", "release", "research", "retrieval", "route", "inference")
# Neither Node nor another tool is on this path.
_PATH = "/usr/bin:/bin"
INDEXES = Path(__file__).parents[1] / "assistant" / "fixtures" / "indexes"


def through_serve(home: Path, cwd: Path, *argv: str) -> dict[str, Any]:
    env = {"DSI_HOME": str(home), "PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "PATH": _PATH}
    value = {"schema": "dsi.cli-call.v1", "command": argv[0], "argv": list(argv[1:])}
    return call([sys.executable, "-m", "dsi_intelligence", "serve"], env=env, cwd=str(cwd), command="cli.run", value=value, deadline_ms=60_000)


def through_node(home: Path, cwd: Path, *argv: str) -> dict[str, Any]:
    env = {"DSI_HOME": str(home), "PATH": os.environ["PATH"]}
    r = subprocess.run(["node", "--no-warnings", f"{ROOT}/src/cli/dsi.mjs", *argv], cwd=cwd, env=env, capture_output=True, text=True, check=False)
    return {"exit": r.returncode, "stdout": r.stdout, "stderr": r.stderr}


@pytest.fixture
def place(tmp_path: Path, repo: Repo) -> dict[str, Any]:
    # The commit ID is fixed, so the recorded index of the assistant tests belongs to this repository too.
    revision = repo.commit({
        "docs/cache.md": "Entries expire after 300 seconds.\nA miss returns null.\n", "src/cache.js": "export function readCache(key) {\n  return key;\n}\n",
        "src/use.js": 'import { readCache } from "./cache.js";\nexport const v = readCache(1);\n',
    })
    for home in ("home", "node", "python"):
        file = tmp_path / home / "code-index" / "example__product" / f"{revision}.json"
        file.parent.mkdir(parents=True, mode=0o700)
        file.write_bytes(gzip.decompress((INDEXES / f"{revision}.json.gz").read_bytes()))
    (tmp_path / "none.json").write_text(canonical({"schema": "dsi.nothing.v1"}))
    (tmp_path / "exclusion.json").write_text(canonical({"version": "v1", "ids": [], "digests": [], "families": []}))
    return {"dir": tmp_path, "clone": str(repo.dir), "revision": revision}


def calls(p: dict[str, Any]) -> list[tuple[str, ...]]:
    ask = ("ask", "--website", p["clone"], "--repo", "example/product", "--revision", p["revision"], "--release", "none")
    return [
        (*ask, "--exclusion", "exclusion.json", "What calls `readCache`?"),
        (*ask, "--path", "docs/", "--exclusion", "exclusion.json", "When do entries expire?"),
        (*ask, "What calls `readCache`?"),
        (*ask, "--exclusion", "exclusion.json", "When do entries expire?"), (*ask, "--exclusion", "exclusion.json", "Is this protocol safe?"),
        (*ask[:-1], "rel_missing", "What calls `readCache`?"),
        ("ask", "no revision"),
        (*ask, "--routed", "--exclusion", "exclusion.json", "What calls `readCache`?"),
        ("intake", "status"), ("intake", "review"), ("intake", "history", "cand_none"), ("intake", "import", "nowhere"), ("intake",),
        ("release", "prepare", "none.json", "--at", AT), ("release", "prepare", "none.json"), ("release", "publish"),
        ("research", "plan", "none.json", "none.json", "--at", AT), ("research", "check", "none.json", "--at", AT), ("research",),
        ("route", "--kind", "research"), ("route", "--kind", "nothing"), ("route", "--kind", "research", "--context=-1"), ("route",),
        ("inference", "status"), ("inference", "enable"), ("inference", "status"), ("inference", "stop"), ("inference", "status"), ("inference", "x"),
        ("retrieval", "nothing"),
    ]


def test_every_forwarded_command_answers_without_node(place: dict[str, Any]) -> None:
    seen = set()
    for argv in calls(place):
        r = through_serve(place["dir"] / "home", place["dir"], *argv)
        assert r["exit"] in (0, 1, 2, 3, 4, 5, 6), (argv, r)
        assert r["stdout"] or r["stderr"], argv
        assert str(place["dir"]) not in r["stderr"], "a refusal names no local path"
        seen.add(argv[0])
    assert seen == set(FORWARDED)


def test_a_question_is_answered_from_exact_source_lines(place: dict[str, Any]) -> None:
    argv = calls(place)[0]
    r = through_serve(place["dir"] / "home", place["dir"], *argv[:-1], "--json", argv[-1])
    answer = json.loads(r["stdout"])
    assert (r["exit"], answer["status"]) == (0, "answered")
    cited = json.dumps(answer)
    assert "src/use.js" in cited and place["revision"] in cited


def _shown(r: dict[str, Any]) -> tuple[Any, ...]:
    # The first line of a problem is the contract. The Node version adds its own help or trace after it.
    return r["exit"], r["stdout"], r["stderr"].split("\n")[0]


@needs_legacy
def test_both_programs_answer_alike(place: dict[str, Any]) -> None:
    different = []
    for argv in calls(place):
        old = _shown(through_node(place["dir"] / "node", place["dir"], *argv))
        new = _shown(through_serve(place["dir"] / "python", place["dir"], *argv))
        if old != new:
            different.append((argv[:1] + argv[-2:], old, new))
    assert not different, "\n\n".join(map(str, different))
