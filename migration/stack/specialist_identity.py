"""Reproduce the canonical identity of an installed rehearsal using the four reference clients."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLIENTS = HERE.parent / "contracts/clients"
sys.path.insert(0, str(CLIENTS / "python"))
from dsi_wire import canonical, digest  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--rust", type=Path, required=True)
    p.add_argument("--go", type=Path, required=True)
    o = p.parse_args()
    report = json.loads(o.report.read_bytes())
    # Keep out timings and paths. The actual workflow, corpus, installed build and judge share these identities.
    body = {
        "build": report["build"],
        "workflow_bundle": report["fresh_execution"], "evaluator": report["evaluation"]["digest"],
        "corpus": report["evaluation"]["corpus_digest"], "profile": report["profile"],
        "model": report["model"], "qualification": report["qualified"],
    }
    text = canonical(body)
    expected = {"canonical": text, "digest": digest(body)}
    rust, go = str(o.rust.resolve()), str(o.go.resolve())
    peers = {
        "rust": [rust], "go": [go], "python": [sys.executable, str(CLIENTS / "python/client.py")],
        "typescript": ["node", str(CLIENTS / "typescript/client.mts")],
    }
    results = {}
    for language, argv in peers.items():
        try:
            done = subprocess.run(
                [*argv, "call", "canonical.digest", canonical({"text": text}), "10000", rust, "serve"],
                capture_output=True, timeout=30, check=False,
            )
            results[language] = done.returncode == 0 and json.loads(done.stdout) == expected
        except (OSError, ValueError, subprocess.SubprocessError):
            results[language] = False
    print(json.dumps({"digest": expected["digest"], "same_bytes_and_digest": results}, sort_keys=True))
    return int(not all(results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
