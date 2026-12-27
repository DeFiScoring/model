"""Runs one list of research calls in the JavaScript reference or in the port. Test-only."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from legacy import ROOT
from research.research_support import run_command

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.protocols.asof import as_of
from dsi_intelligence.research._url import is_https
from dsi_intelligence.research.gaps import find_gaps
from dsi_intelligence.research.maintenance import check_scope
from dsi_intelligence.research.queue import open_queue
from dsi_intelligence.research.reliability import citations_in_code, reliability_findings
from dsi_intelligence.research.snapshot import check_snapshot, diff_snapshots

# A call is [name, arguments]. "gone" and "served" change what the queue is told about withdrawals and the release.
_JS = """
import { readFileSync } from "node:fs";
const { root, base, ops } = JSON.parse(readFileSync(0, "utf8")), load = (f) => import(`${root}/src/${f}.mjs`);
const { openQueue } = await load("research/queue"), { findGaps } = await load("research/gaps"), { checkSnapshot, diffSnapshots } = await load("research/snapshot");
const { reliabilityFindings, citationsInCode } = await load("research/reliability"), { checkScope } = await load("research/maintenance"), { asOf } = await load("domain/protocols/asof");
const command = await load("research/command");
let gone = [], served = [], q = null;
const open = () => (q ??= openQueue({ dir: `${base}/queue`, watermark: `${base}/marks/q.json`, withdrawn: () => gone, released: (x) => served.includes(x), simulated: true }));
const url = (x) => { let u; try { u = new URL(x); } catch { return false; } return u.protocol === "https:" && u.username === ""; };
const run = { gone: (x) => { gone = x; }, served: (x) => { served = x; }, submit: ({ gaps, ...o }) => open().submit(gaps, o), list: (x) => open().list(x), withdrawn: () => open().withdrawn(), close: (x) => open().close(x),
  check: (x) => { checkSnapshot(x); return "ok"; }, diff: ({ before, after, ...o }) => diffSnapshots(before, after, o), url, scope: (x) => { checkScope(x); return "ok"; }, reliability: reliabilityFindings,
  gaps: ({ views = [], ...x }) => findGaps({ ...x, views: views.map(([d, at, o]) => asOf(d, at, o)) }), cites: ({ chunks, ids, digests }) => citationsInCode(chunks, ids, digests),
  command: async ({ argv, home }) => { let out = ""; const code = await command.run(argv, { env: { DSI_HOME: home }, out: (s) => { out += s; }, err: () => {} }); return [code, out]; } };
const results = [];
for (const [name, x] of ops) { try { results.push({ ok: (await run[name](x)) ?? null }); } catch (e) { results.push({ error: e.kind ? `${e.kind}:${e.code}` : e.name }); } }
process.stdout.write(JSON.stringify(results));
"""


def in_legacy(base: Path, ops: list[list[Any]]) -> list[dict[str, Any]]:
    given = json.dumps({"root": ROOT, "base": str(base), "ops": ops}).encode()
    r = subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", _JS], input=given, capture_output=True, check=False)
    assert r.returncode == 0, r.stderr.decode()
    return json.loads(r.stdout)


def in_python(base: Path, ops: list[list[Any]]) -> list[dict[str, Any]]:
    now: dict[str, Any] = {"gone": [], "served": [], "queue": None}

    def queue() -> Any:
        if now["queue"] is None:
            now["queue"] = open_queue(
                dir=base / "queue", watermark=base / "marks" / "q.json", withdrawn=lambda: now["gone"], released=lambda x: x in now["served"], simulated=True,
            )
        return now["queue"]

    def told(name: str) -> Any:
        return lambda x: now.update({name: x})

    def ok(check: Any) -> Any:
        return lambda x: "ok" if check(x) else None

    def with_views(x: dict[str, Any]) -> Any:
        return find_gaps(**{**x, "views": [as_of(d, **at, **o) for d, at, o in x.get("views", [])]})

    def cli(x: dict[str, Any]) -> Any:
        r = run_command(x["argv"], Path(x["home"]))
        return [r.code, r.text]

    calls = {
        "gone": told("gone"), "served": told("served"), "submit": lambda x: queue().submit(**x), "list": lambda x: queue().list(**x),
        "withdrawn": lambda _: queue().withdrawn(), "close": lambda x: queue().close(**x), "check": ok(check_snapshot),
        "diff": lambda x: diff_snapshots(x["before"], x["after"], withdrawn=x.get("withdrawn", ())), "url": is_https, "scope": ok(check_scope),
        "reliability": lambda x: reliability_findings(**x), "gaps": with_views, "command": cli,
        "cites": lambda x: citations_in_code(x["chunks"], x["ids"], x["digests"]),
    }
    out = []
    for name, x in ops:
        try:
            out.append({"ok": calls[name](x)})
        except DsiError as e:
            out.append({"error": f"{e.kind}:{e.code}"})
    return json.loads(json.dumps(out))
