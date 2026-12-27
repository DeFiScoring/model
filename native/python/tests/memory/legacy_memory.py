"""Runs one list of memory operations in the JavaScript reference or in the port, on stores in a directory. Test-only."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from legacy import ROOT

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.access import open_access
from dsi_intelligence.memory.admission import check_attempt, check_experience
from dsi_intelligence.memory.fingerprint import fingerprint
from dsi_intelligence.memory.store import open_memory

# An operation is [name, arguments]. "state", "clock" and "exclusion" change what the store is asked with.
_JS = """
import { readFileSync } from "node:fs";
const { root, base, ops } = JSON.parse(readFileSync(0, "utf8")), load = (f) => import(`${root}/src/${f}.mjs`);
const { openMemory } = await load("memory/store"), { openAccess } = await load("memory/access"), { createImpactMap } = await load("knowledge/release/impact");
const { exclusionList } = await load("knowledge/release/exclusion"), { checkAttempt, checkExperience } = await load("memory/admission"), { fingerprint } = await load("memory/fingerprint");
let state = { sequence: 1, withdrawn: [] }, clock = "2026-01-02T00:00:00Z", lists = { version: "none" };
const open = () => openMemory({ simulated: true, attempts: `${base}/attempts`, verified: `${base}/verified`, watermarks: `${base}/marks`, impact: createImpactMap(), revocations: () => state, exclusion: exclusionList(lists), now: () => Date.parse(clock) });
let m = open();
const run = { state: (x) => { state = x; }, clock: (x) => { clock = x; }, exclusion: (x) => { lists = x; m = open(); }, reopen: () => { m = open(); },
  checkAttempt: (x) => { checkAttempt(x, exclusionList(lists)); return "ok"; }, checkExperience: (x) => { checkExperience(x, exclusionList(lists)); return "ok"; }, fingerprint,
  advice: (x) => openAccess(m).advice(x), checkPlan: (x) => openAccess(m).checkPlan(x) };
process.stdout.write(JSON.stringify(ops.map(([name, x]) => { try { return { ok: (run[name] ? run[name](x) : m[name](x)) ?? null }; } catch (e) { return { error: e.kind ? `${e.kind}:${e.code}` : e.name }; } })));
"""


def in_legacy(base: Path, ops: list[list[Any]]) -> list[dict[str, Any]]:
    given = json.dumps({"root": ROOT, "base": str(base), "ops": ops}).encode()
    r = subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", _JS], input=given, capture_output=True, check=False)
    assert r.returncode == 0, r.stderr.decode()
    return json.loads(r.stdout)


def in_python(base: Path, ops: list[list[Any]]) -> list[dict[str, Any]]:
    now = {"state": {"sequence": 1, "withdrawn": []}, "clock": "2026-01-02T00:00:00Z", "exclusion": {"version": "none"}}

    def open_():
        return open_memory(
            simulated=True, attempts=base / "attempts", verified=base / "verified", watermarks=base / "marks", impact=create_impact_map(),
            revocations=lambda: now["state"], exclusion=exclusion_list(**now["exclusion"]), now=lambda: utc_ms(now["clock"]),
        )

    m = open_()

    def run(name: str, x: Any) -> Any:
        nonlocal m
        if name in now:
            now[name] = x
            m = open_() if name == "exclusion" else m
        elif name == "reopen":
            m = open_()
        elif name in ("checkAttempt", "checkExperience"):
            {"checkAttempt": check_attempt, "checkExperience": check_experience}[name](x, exclusion_list(**now["exclusion"]))
            return "ok"
        elif name == "fingerprint":
            return fingerprint(**x)
        elif name == "recordAttempt":
            return m.record_attempt(x)
        elif name in ("advice", "checkPlan"):
            return getattr(open_access(m), {"checkPlan": "check_plan"}.get(name, name))(**x)
        else:
            return getattr(m, name)(**x)

    out = []
    for name, x in ops:
        try:
            out.append({"ok": run(name, x)})
        except DsiError as e:
            out.append({"error": f"{e.kind}:{e.code}"})
    return json.loads(json.dumps(out))


def stored(base: Path) -> dict[str, bytes]:
    names = ("attempts/journal.jsonl", "verified/journal.jsonl", "marks/attempts.json", "marks/verified.json")
    return {n: (base / n).read_bytes() for n in names if (base / n).exists()}
