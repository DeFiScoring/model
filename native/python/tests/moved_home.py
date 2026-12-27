"""Writes one private home with the JavaScript reference: every store that Python takes over, each with something withdrawn. Test-only.

`python tests/moved_home.py FILE` writes the committed copy again. All content is synthetic.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from inference.inference_support import node  # noqa: E402
from intake.intake_legacy import node as intake_node  # noqa: E402
from knowledge.test_prepare_parity import authority_admissions  # noqa: E402
from memory.legacy_memory import in_legacy as memory  # noqa: E402
from memory.memory_support import attempt, repair, submission  # noqa: E402
from research.legacy_research import in_legacy as research  # noqa: E402
from research.research_support import AT, closing, gaps_of, src, v2  # noqa: E402

KEPT, GONE = repair("exp.kept", parents=["doc.kept"]), repair("exp.gone", parents=["doc.gone"], body={"fixture_digest": "b" * 64})
GAPS = sorted((g for i in ("one", "two", "three") for g in gaps_of([src(i)], [v2(i)])), key=lambda g: g["evidence"]["source_ids"])
SERVED = ["doc.new"]
HALT = {"event_id": "halt:one", "kind": "halt", "reason": "operator"}
_INTAKE = """const c = await at("src/intake/command.mjs"); const out = [];
for (const argv of given.argvs) { const said = []; const code = await c.run(argv, { env: { DSI_HOME: given.home }, out: (s) => said.push(s) }); out.push([code, JSON.parse(said.join(""))]); } say(out);"""
_TELEMETRY = """const { openLedger } = await load("telemetry/ledger"), { setSwitch } = await load("telemetry/kill-switch"), { mkdirSync } = await import("node:fs");
mkdirSync(data.dir, { recursive: true }); setSwitch(`${data.dir}/inference.switch`, "stopped");
const l = openLedger({ file: `${data.dir}/calls.jsonl`, now: () => 1767225600000 }); l.append(data.halt); l.close(); say("ok");"""


def make(home: Path, work: Path) -> None:
    """home: a new directory outside every checkout. work: another one for the files that the imports read."""

    def intake(*argvs: tuple[Any, ...]) -> list[Any]:
        out = intake_node(_INTAKE, {"home": str(home), "argvs": [[str(a) for a in argv] for argv in argvs]})
        # 1 only says that the real research exports are missing here.
        assert all(code in (0, 1) for code, _ in out), out
        return out

    folder = work / "download"
    folder.mkdir(parents=True)
    (folder / "kept.md").write_text("Text that stays.")
    (folder / "withdrawn.md").write_text("Text that was withdrawn.")
    intake(("inventory", folder, "--exported-by", "owner"), ("review",))
    items = json.loads((home / "research" / "review-queue.json").read_text("utf-8"))["items"]

    def decide(at: str, **dispositions: str) -> None:
        lines = [
            {"source_key": i["source_key"], "sha256": i["sha256"], "disposition": dispositions[i["path"].removesuffix(".md")], "access_class": "public",
             "source_state": "proposed", "reason": "ok"}
            for i in items if i["path"].removesuffix(".md") in dispositions
        ]
        (work / "review.json").write_text(json.dumps({"schema": "dsi.intake-review.v1", "reviewer": "r", "decided_at": at, "items": lines}))
        intake(("decide", work / "review.json"), ("import", folder, "--approved"))

    decide("2026-01-01T00:00:00Z", kept="import", withdrawn="import")
    decide("2026-01-02T00:00:00Z", withdrawn="hold")
    admitted = authority_admissions(work / "admitted")
    assert admitted["results"] == ["done"] * 4
    for part in ("research/admissions", "watermarks"):
        for f in sorted((work / "admitted" / part).rglob("*.json*")):
            to = home / f.relative_to(work / "admitted")
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes(f.read_bytes())
    out = memory(home, [
        ["recordAttempt", attempt()], ["admit", submission(KEPT)], ["admit", submission(GONE)],
        ["withdraw", {"input": "doc.gone", "reason": "Wrong.", "at": "2026-01-12T00:00:00Z"}],
    ])
    assert all("ok" in x for x in out), out
    out = research(home, [
        ["served", SERVED], ["submit", {"gaps": GAPS, "at": AT}], ["close", closing(GAPS[0], ["doc.new"])], ["gone", [GAPS[1]["evidence"]["source_ids"][0]]],
        ["submit", {"gaps": [], "at": AT}],
    ])
    assert all("ok" in x for x in out), out
    assert node(_TELEMETRY, {"dir": str(home / "attempts"), "halt": HALT}) == "ok"


def files_of(home: Path) -> dict[str, bytes]:
    """Every file except the databases that only hold a lock."""
    return {f.relative_to(home).as_posix(): f.read_bytes() for f in sorted(home.rglob("*")) if f.is_file() and f.suffix != ".lockdb"}


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as t:
        make(Path(t) / "home", Path(t) / "work")
        found = {k: base64.b64encode(v).decode() for k, v in files_of(Path(t) / "home").items()}
    Path(sys.argv[1]).write_text(json.dumps({"note": "Synthetic. Written by the JavaScript reference with tests/moved_home.py.", "files": found}, indent=1) + "\n")
