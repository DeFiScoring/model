"""End-to-end scenarios through an installed `dsi`. Expected results are written by hand.

A scenario of report.SCENARIOS that is not here yet is named as missing in every report, and the rehearsal cannot pass.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "contracts/clients/python"))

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
    if not done.stdout:
        raise Wrong(f"no output, exit {done.returncode}: {done.stderr[:300]!r}")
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


class Model:
    """A stand-in for a local model server. It quotes the evidence that it was given, and counts the calls."""

    def __init__(self, quote: str, text: str) -> None:
        self.calls = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                self.answer(b"{}", "application/json")

            def do_POST(self) -> None:
                outer.calls += 1
                call = json.loads(self.rfile.read(int(self.headers["content-length"])))
                blocks = re.findall(r'<evidence label="(E\d+)"[^>]*>\n(.*?)\n</evidence>', call["messages"][-1]["content"], re.S)
                label = next((name for name, body in blocks if quote in body), None)
                claims = [{"text": text, "evidence": [label], "quote": quote}] if label else []
                said = json.dumps({"claims": claims, "uncertainty": [], "missing": []})
                usage = {"prompt_tokens": 10, "completion_tokens": 10}
                event = {"model": "tiny", "choices": [{"delta": {"content": said}, "finish_reason": "stop"}], "usage": usage}
                self.answer(f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n".encode(), "text/event-stream")

            def answer(self, body: bytes, kind: str) -> None:
                self.send_response(200)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def file(self, work: Path) -> str:
        size = {"context_tokens": 32768, "max_output_tokens": 1024, "shared_bytes": 1000, "own_bytes_per_token": 10, "memory_bytes": 100_000_000}
        model = {"allow_unqualified": True, "dialect": "llama.cpp", "model_id": "tiny", "model_digest": "1" * 64}
        endpoint = f"http://127.0.0.1:{self.server.server_address[1]}"
        (work / "model.json").write_text(json.dumps({**model, **size, "endpoint": endpoint}))
        return str(work / "model.json")


NOTE = "Reserve factors of the Heron market are reviewed every quarter."
CODE = "export const HERON_RESERVE_FACTOR = 0.15;\n\n/** The reserve factor of the Heron market. */\nexport function reserveFactor() {\n  return HERON_RESERVE_FACTOR;\n}\n"


def product(program: Path, work: Path) -> tuple[Path, str]:
    """A synthetic product whose index the Go part has built."""
    repo = work / "product"
    revision = commit(repo, {"src/heron.mjs": CODE, "README.md": "# Heron\n"})
    expect(dsi(program, work, "index", "build", "--repo", str(repo), "--name", "example/heron", "--rev", revision)[0], 0)
    # Inference is off until the operator switches it on.
    expect(dsi(program, work, "inference", "enable")[0], 0)
    (work / "none.json").write_text(json.dumps({"version": "none"}))
    return repo, revision


def question(program: Path, work: Path, repo: Path, revision: str, model: Model, *more: str) -> tuple[int, dict[str, Any]]:
    given = ["--website", str(repo), "--repo", "example/heron", "--revision", revision, "--exclusion", str(work / "none.json"), "--backend", model.file(work)]
    code, text = dsi(program, work, "ask", *given, *more, "--json", "What does reserveFactor of the Heron market return, and why?")
    found: dict[str, Any] = json.loads(text)
    return code, found


def indexed_code(program: Path, work: Path) -> None:
    repo, revision = product(program, work)
    model = Model("return HERON_RESERVE_FACTOR;", "The function returns `HERON_RESERVE_FACTOR`.")
    code, found = question(program, work, repo, revision, model, "--release", "none")
    expect((code, found["status"], len(found["claims"])), (0, "answered", 1))
    cited = [c for e in found["evidence"] if e["id"] in found["claims"][0]["evidence"] for c in e["citations"]]
    expect([(c["kind"], c["commit"], c["path"], c["blob"]) for c in cited], [("git", revision, "src/heron.mjs", git(repo, "rev-parse", f"{revision}:src/heron.mjs"))])
    # The cited bytes, cut from the file here and not by any program of dsi.
    span = CODE.encode()[cited[0]["start_byte"] : cited[0]["end_byte"]]
    expect((b"return HERON_RESERVE_FACTOR;" in span, cited[0]["span_sha256"]), (True, hashlib.sha256(span).hexdigest()))
    expect(model.calls > 0, True)
    # The same model with a quote that is in no evidence: the answer has to be withheld.
    invented = Model("return HERON", "The function returns 0.99.")
    code, found = question(program, work, repo, revision, invented, "--release", "none")
    expect((code, found["status"], found["claims"]), (5, "abstained", []))


def restricted_research(program: Path, work: Path) -> None:
    repo, revision = product(program, work)
    python = program.resolve().parent.parent / "libexec/dsi/python/bin/python"
    made = subprocess.run([str(python), str(HERE / "research.py"), str(work), "restricted", NOTE], capture_output=True, text=True, timeout=60)
    expect((made.returncode, made.stderr), (0, ""))
    model = Model("reviewed every quarter", "Reserve factors are reviewed every quarter.")
    more = ("--release", made.stdout.strip(), "--knowledge", str(work / "knowledge.json"))
    code, found = question(program, work, repo, revision, model, *more)
    expect((code, found["status"], found["abstention_reason"], found["claims"]), (5, "abstained", "inference_policy_denied", []))
    expect(model.calls, 0)


RUN: dict[str, Scenario] = {SCENARIOS[0]: indexed_code, SCENARIOS[2]: restricted_research, SCENARIOS[9]: changed_upstream}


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
