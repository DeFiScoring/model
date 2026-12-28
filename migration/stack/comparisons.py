"""Compares the real Rust programs with the pinned website, at both revisions of each lock.

comparisons.py PROGRAMS WEBSITE prints one line of JSON for each comparison. PROGRAMS is the folder of the built examples. The
tests of the evaluator use stand-ins for these programs, so this is the only place where a changed Rust answer is noticed.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: The command of `dsi_eval.coverage`, and the example that it needs with its variable.
NEEDS = {"verification": None, "live": ("lending_trace", "DSI_LENDING_PROGRAM"), "chain": ("source_answers", "DSI_CHAIN_PROGRAM")}
REVISIONS = ("before", "current")


def compare(name: str, revision: str, programs: Path, website: Path) -> dict[str, object]:
    env = {"PATH": os.environ["PATH"], "DSI_WEBSITE_REPO": str(website)}
    if need := NEEDS[name]:
        program = programs / need[0]
        env |= {need[1]: str(program), f"{need[1]}_SHA256": hashlib.sha256(program.read_bytes()).hexdigest()}
    line = [sys.executable, "-m", "dsi_eval.coverage", name, revision]
    done = subprocess.run(line, cwd=ROOT / "native/python/eval", env=env, capture_output=True, text=True, timeout=300)
    # A pass needs an answer too: a command that says nothing has compared nothing.
    try:
        result = json.loads(done.stdout)["digest"]
    except (ValueError, KeyError, TypeError):
        result = None
    return {"comparison": f"{name} {revision}", "exit": done.returncode, "digest": result, "passed": done.returncode == 0 and result is not None, "error": done.stderr[-300:]}


def main(programs: Path, website: Path) -> int:
    rows = [compare(name, revision, programs, website) for name in NEEDS for revision in REVISIONS]
    for row in rows:
        print(json.dumps(row))
    return int(not all(row["passed"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()))
