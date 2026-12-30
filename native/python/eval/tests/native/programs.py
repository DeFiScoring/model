"""The programs of the native runtime for the tests: the Go commands, built once for each run, and a Python for the runtime.

A missing program is None, so that its readers are `unavailable`. A program that is there and fails raises. The tests here
need both and fail without them. They are not skipped.
"""

import atexit
import json
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from dsi_eval.core.canonical import loads
from dsi_eval.core.errors import ROOT
from dsi_eval.wire.client import call

HERE = Path(__file__).resolve().parent
GO, RUNTIME = ROOT / "native/go", ROOT / "native/python"
MISSING = "needs Go, and a Python with the packages of the runtime. See native/python/eval/README.md"
DEADLINE_MS = 120_000


@lru_cache(maxsize=1)
def go_programs() -> Path | None:
    """A temporary folder with dsi-engineering and dsi-trial-probe. The second one is probe.go, which Go sees as a command of its module."""
    if shutil.which("go") is None:
        return None
    folder = Path(tempfile.mkdtemp(prefix="dsi-go-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    overlay = folder / "overlay.json"
    overlay.write_text(json.dumps({"Replace": {str(GO / "cmd/dsi-trial-probe/main.go"): str(HERE / "probe.go")}}), "utf-8")
    argv = ["go", "build", "-trimpath", "-buildvcs=false", f"-overlay={overlay}", "-o", f"{folder}/", "./cmd/dsi-engineering", "./cmd/dsi-trial-probe"]
    built = subprocess.run(argv, cwd=GO, capture_output=True, text=True, check=False)
    if built.returncode:
        raise AssertionError(f"the Go programs do not build:\n{built.stderr[-4000:]}")
    return folder


@lru_cache(maxsize=1)
def runtime_python() -> Path | None:
    """DSI_RUNTIME_PYTHON, or the environment that `uv sync` makes in native/python. It only supplies the packages: the code is always that of this checkout."""
    named = os.environ.get("DSI_RUNTIME_PYTHON")
    python = Path(named) if named else RUNTIME / ".venv/bin/python"
    if not python.is_file():
        return None
    # -P and an absolute module path: nothing of the current folder is imported.
    ready = subprocess.run([str(python), "-P", "-c", "import cryptography, jsonschema, referencing, regex"], capture_output=True, check=False)
    return python.absolute() if ready.returncode == 0 else None


def environment(home: Path | None = None) -> dict[str, str]:
    given = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(RUNTIME)}
    if tmpdir := os.environ.get("TMPDIR"):
        given["TMPDIR"] = tmpdir
    return given if home is None else {**given, "DSI_HOME": str(home)}


def build_index(go: Path, home: Path, *, clone: Path, repo: str, revision: str) -> Path:
    """The file that `dsi-engineering index build` stored."""
    argv = [str(go / "dsi-engineering"), "index", "build", "--repo", str(clone), "--name", repo, "--rev", revision]
    subprocess.run(argv, env=environment(home), capture_output=True, check=True)
    (file,) = (home / "code-index").glob(f"*/{revision}.json")
    return file


def stored_index(file: Path) -> dict:
    """The index in that file. Its first line is a digest."""
    return loads(file.read_bytes().partition(b"\n")[2])["index"]


def probe(go: Path, command: str, value: dict) -> dict:
    """Asks probe.go."""
    return call([str(go / "dsi-trial-probe")], command, value, deadline_ms=DEADLINE_MS, env=environment())


def runtime_part(python: Path, command: str, value: dict, home: Path | None = None):
    """Asks runtime_parts.py in a process of the runtime."""
    return call([str(python), "-P", str(HERE / "runtime_parts.py")], command, value, deadline_ms=DEADLINE_MS, env=environment(home))


def search(python: Path, home: Path, *, clone: Path, repo: str, revision: str, as_of: str, query: str, k: int = 20) -> dict:
    """`retrieval.search` of `dsi-intelligence serve`, with the exclusion list of the home folder and no research."""
    value = {"repo": repo, "clone": str(clone), "revision": revision, "as_of": as_of, "query": query, "k": k, "sources": None}
    return call([str(python), "-P", "-m", "dsi_intelligence", "serve"], "retrieval.search", value, deadline_ms=DEADLINE_MS, env=environment(home))
