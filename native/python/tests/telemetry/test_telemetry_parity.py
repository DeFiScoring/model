"""The port against the legacy reference: the same numbers, the same bytes on disk, and one lock for both."""

from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

from inference.inference_support import node, node_argv, node_input
from legacy import legacy, needs_legacy
from telemetry.telemetry_support import BIG, POOLS, RATES, make, reviewed, settled, stop_event, want
from telemetry.test_ledger import CONTENDER, PACKAGE

from dsi_intelligence.telemetry.economics import accepted_tasks, cost_report, percentile
from dsi_intelligence.telemetry.ledger import LedgerError, open_ledger

pytestmark = needs_legacy
R = random.Random(119)
F = "src/telemetry/economics.mjs"
OUTCOMES = ["completed", "completed", "completed", "failed", "orphaned", "cancelled"]


def measure() -> Any:
    return R.choice([None, 0, 1, 7, 100.5, 0.1, 1e-7, 3_600_000, 123456.789, 2**40])


def history() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for _ in range(R.randrange(12)):
        task, attempt, kind = R.choice("abż"), R.randrange(3), R.random()
        rid = {"reservation_id": f"{task}:{attempt}"}
        if kind < 0.2:
            events.append({"kind": "reserve", "task_id": task, "attempt": attempt, **rid})
        elif kind < 0.6:
            o = {k: measure() for k in ("queue_ms", "ttft_ms", "decode_ms") if R.random() < 0.4}
            o |= {"energy_wh": measure()} if R.random() < 0.3 else {}
            o |= {"synthetic": R.choice([True, False])} if R.random() < 0.3 else {}
            events.append(settled(task, attempt, outcome=R.choice(OUTCOMES), wall_ms=R.choice([0, 1, 0.5, 3_600_000, 99999.9]), **rid, **o))
        else:
            o = {"attempt": attempt} if R.random() < 0.7 else {}
            events.append(reviewed(task, R.choice(["r1", "r2", "w", "W"]), R.choice(["accepted", "accepted", "rejected"]), **{"review_minutes": R.choice([30, 0, 1.5, None, 7]) if R.random() < 0.3 else 30, **o}))
    return events


def test_costs_acceptances_and_percentiles() -> None:
    cases = []
    for _ in range(4000):
        rates = {k: v for k, v in RATES.items() if R.random() > 0.03} | ({"services_micros": R.choice([5, 0.5, None, "1"])} if R.random() < 0.2 else {})
        cases.append((history(), rates, {k: R.choice([["w"], ["w", "r2"], []]) for k in "abż" if R.random() < 0.9}))
    want_all = legacy([(F, "costReport", [e, r, {"writers": w}]) for e, r, w in cases])
    got = json.loads(json.dumps([{"ok": cost_report(e, r, writers=w)} for e, r, w in cases]))
    assert got == want_all
    assert {w["ok"]["per_accepted_status"] for w in want_all} == {"known", "unknown", "undefined"}
    assert [{"ok": accepted_tasks(e, writers=w)} for e, _, w in cases] == legacy([(F, "acceptedTasks", [e, {"writers": w}]) for e, _, w in cases])
    lists = [([measure() for _ in range(R.randrange(30))], R.choice([0, 1, 50, 95, 99, 100])) for _ in range(500)]
    assert [{"ok": percentile(*x)} for x in lists] == legacy([(F, "percentile", list(x)) for x in lists])


ODD: list[Any] = [None, "", "a", "A b", "a/b", "/a", "a/b/c", "ż", "a\n", "x" * 128, "x" * 129, 0, 1, -1, 1.5, 2.0**53, True, False, [], {}, "accepted", "operator", "USD", "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00Z", "actual"]
VALIDATE = """
const { validateEvent } = await load("telemetry/ledger");
say(data.map((e) => { try { validateEvent(e); return "ok"; } catch (x) { return [x.code, x.detail ?? null]; } }));
"""
NAMES = [
    "event_id", "kind", "at", "task_id", "attempt", "span_id", "reservation_id", "owner", "actor", "pool", "model_id", "backend", "synthetic", "context_tokens", "tokens_reserved", "tokens_in", "tokens_out", "tokens_charged",
    "tokens_basis", "steps", "wall_reserved_ms", "wall_ms", "queue_ms", "cold_load_ms", "ttft_ms", "decode_ms", "shared_bytes", "own_bytes", "peak_bytes", "energy_wh", "currency", "review_minutes", "outcome", "decision", "error_code",
    "reason", "limit", "retry", "prompt", "text", "constructor", "Path", "",
]


def test_which_events_have_a_place() -> None:
    base = {"event_id": "e", "kind": "halt", "at": "2026-01-01T00:00:00.000Z", "reason": "operator"}
    events = [{**base, n: v} for n in NAMES for v in ODD] + [{**base, "kind": k} for k in ("reserve", "settle", "memory_released", "breach", "halt", "resume", "review", "x")]
    events += [{k: v for k, v in base.items() if k != gone} for gone in base]

    def check(e: dict[str, Any]) -> Any:
        from dsi_intelligence.telemetry.ledger import validate_event

        try:
            validate_event(e)
        except LedgerError as x:
            return x.code
        return "ok"

    said = node(VALIDATE, events)
    assert [check(e) for e in events] == [x if x == "ok" else x[0] for x in said]
    assert said.count("ok") > 100


METER = """
const { openLedger } = await load("telemetry/ledger"); const { createMeter } = await load("telemetry/meter"); const out = [];
for (const c of data.cases) {
  const o = { ledger: openLedger({ now: () => 0 }), pools: data.pools, ...c.budgets, owner: "run-1" }; let m = createMeter(o); const said = [];
  for (const [name, args] of c.steps) {
    if (name === "restart") { m = createMeter({ ...o, owner: args[0] }); continue; }
    try { said.push(m[name](...args) ?? null); } catch (e) { said.push({ error: e.code ?? e.name }); }
  }
  out.push({ said, snapshot: m.snapshot(), events: o.ledger.events().map(({ event_id, ...e }) => e) });
}
say(out);
"""


def steps() -> list[Any]:
    out: list[Any] = []
    for _ in range(R.randrange(1, 14)):
        task, attempt, k = R.choice(["task.a", "task.b"]), R.randrange(3), R.random()
        if k < 0.45:
            o = {"pool": "simulation"} if R.random() < 0.1 else {}
            out.append(["reserve", [want(task, attempt=attempt, own_bytes=R.choice([0, 10**9, 3 * 10**9]), tokens=R.choice([10, 100, 400]), model_id=R.choice(["m", "n"]), **o)]])
        elif k < 0.75:
            o = {"outcome": R.choice(["completed", "failed", "x"]) if R.random() < 0.9 else None, "wall_ms": R.choice([0, 5, 1.5, 5000])}
            o |= {"tokens_in": R.choice([1, 300, None]), "tokens_out": R.choice([1, None])} if R.random() < 0.8 else {}
            o |= {"dispatched": False} if R.random() < 0.1 else {}
            o |= {"memory_held": True} if R.random() < 0.3 else {}
            o |= R.choice([{"ttft_ms": 1.5}, {"energy_wh": None}, {"prompt": "x"}]) if R.random() < 0.2 else {}
            out.append(["settle", [f"{task}:{attempt}", o]])
        elif k < 0.82:
            out.append(["releaseMemory", [f"{task}:{attempt}"]])
        elif k < 0.88:
            out.append(["halt", ["operator"]])
        elif k < 0.93:
            out.append(["resume", [R.choice([{"actor": "owner", "reason": "checked"}, {"reason": "checked"}])]])
        elif k < 0.96:
            out.append(["restart", [R.choice(["run-1", "run-2"])]])
            out.append(["recover", []])
        else:
            out.append(["review", [{"task_id": task, "actor": "r", "decision": R.choice(["accepted", "rejected"]), "review_minutes": 5, **({"attempt": attempt} if R.random() < 0.5 else {})}]])
    return out


def test_every_step_of_a_meter_and_the_ledger_it_leaves() -> None:
    def budgets() -> dict[str, Any]:
        return {"task_budget": {**BIG, "max_tokens": R.choice([500, 10**6]), "max_wall_ms": R.choice([3000, 10**9])}, "run_budget": {**BIG, "max_steps": R.choice([3, 1000])}}

    cases = [{"steps": steps(), "budgets": budgets()} for _ in range(3000)]

    def go(c: dict[str, Any]) -> dict[str, Any]:
        o = {"ledger": open_ledger(now=lambda: 0), **c["budgets"], "owner": "run-1"}
        m, said = make(**o), []
        for name, args in c["steps"]:
            if name == "restart":
                m = make(**{**o, "owner": args[0]})
                continue
            f = getattr(m, "release_memory" if name == "releaseMemory" else name)
            try:
                said.append(f(args[0], **args[1]) if name == "settle" else f(**args[0]) if name in ("reserve", "resume", "review") else f(*args))
            except LedgerError as e:
                said.append({"error": e.code})
        return {"said": said, "snapshot": m.snapshot(), "events": [{k: v for k, v in e.items() if k != "event_id"} for e in o["ledger"].events()]}

    wanted = node(METER, {"cases": cases, "pools": POOLS})
    differ = []
    for c, w in zip(cases, wanted, strict=True):
        g = go(c)
        for x in (g, w):  # what a review and a resume return is the ledger entry, whose identifier can be random
            x["said"] = [{"duplicate": s["duplicate"]} if isinstance(s, dict) and "event" in s else s for s in x["said"]]
        if name_of_resume(g) != name_of_resume(w):
            differ.append((c, g, w))
    assert differ == [], f"{len(differ)} differ, first: {differ[:1]}"


def name_of_resume(x: dict[str, Any]) -> dict[str, Any]:
    """resume() of the port returns nothing. The legacy returns nothing useful either."""
    return {**x, "said": [None if s == {"duplicate": False} else s for s in x["said"]]}


WRITE = """
const { openLedger } = await load("telemetry/ledger"); const l = openLedger({ file: data.file, now: () => 1767225600000 });
for (const e of data.events) l.append(e);
const out = { torn: l.recovered_torn_line, events: l.events() }; if (data.die) process.kill(process.pid, "SIGKILL"); l.close(); say(out);
"""
NUMBERS = [0, 1, 1.5, 0.1, 1e-7, 1e20, 1e21, 123456789.125, 5e-324, 1.7976931348623157e308, 100.0, 2**53 - 1]


def entries(who: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"event_id": f"halt:{who}", "kind": "halt", "reason": "operator"}]
    for i, n in enumerate(NUMBERS):
        out.append({"kind": "review", "event_id": f"review:{who}:{i}", "task_id": "t", "actor": who, "decision": "accepted", "review_minutes": n, "energy_wh": None, "at": "2026-01-01T00:00:00.000Z"})
    return out


def test_each_side_writes_the_same_bytes_and_continues_the_file_of_the_other(tmp_path: Path) -> None:
    ours, theirs = tmp_path / "a.jsonl", tmp_path / "b.jsonl"

    def write(file: Path, events: list[Any]) -> list[Any]:
        ledger = open_ledger(file=file, now=lambda: 1767225600000)
        for e in events:
            ledger.append(e)
        ledger.close()
        return ledger.events()

    for round_ in range(3):
        a, b = entries(f"x{round_}"), entries(f"y{round_}")
        write(ours, a)
        node(WRITE, {"file": str(theirs), "events": a})
        assert ours.read_bytes() == theirs.read_bytes()
        node(WRITE, {"file": str(ours), "events": b})
        write(theirs, b)
        assert ours.read_bytes() == theirs.read_bytes()
    seen = node(WRITE, {"file": str(ours), "events": []})["events"]
    assert seen == write(ours, []) and len(seen) == 6 * (len(NUMBERS) + 1)


def test_each_side_recovers_from_the_crash_of_the_other(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    died = subprocess.run(node_argv(f"const say = () => {{}};\n{WRITE}"), input=node_input({"file": str(file), "events": [stop_event(1)], "die": True}), capture_output=True)
    assert died.returncode == -signal.SIGKILL
    with file.open("ab") as f:
        f.write(b'{"seq":1,"pr')
    ledger = open_ledger(file=file)
    assert (ledger.recovered_torn_line, len(ledger.events())) == (True, 1)
    ledger.close()
    code = f"import os\nfrom dsi_intelligence.telemetry.ledger import open_ledger\nl = open_ledger(file={str(file)!r})\nl.append({stop_event(2)!r})\nos.write(l._fd, b'{{\"seq\":2')\nos.kill(os.getpid(), 9)"
    assert subprocess.run([sys.executable, "-c", code], cwd=PACKAGE).returncode == -signal.SIGKILL
    said = node(WRITE, {"file": str(file), "events": [stop_event(3)]})
    assert (said["torn"], [e["event_id"] for e in said["events"]]) == (True, ["halt:1", "halt:2", "halt:3"])


LOCKED = 'const { openLedger } = await load("telemetry/ledger"); try { openLedger({ file: data }); say("open"); } catch (e) { say(e.code); }'
NODE_CONTENDER = """
const { openLedger } = await load("telemetry/ledger"); const { createMeter } = await load("telemetry/meter"); const { setTimeout: sleep } = await import("node:timers/promises");
for (let done = 0; done < 10;) {
  let ledger; try { ledger = openLedger({ file: data.file }); } catch (e) { if (e.code !== "ledger_locked") throw e; await sleep(2); continue; }
  const m = createMeter({ ledger, pools: data.pools, task_budget: { max_tokens: 1e6, max_wall_ms: 1e9, max_steps: 25 }, run_budget: data.big });
  const r = m.reserve({ ...data.want, attempt: data.me * 1000 + done });
  if (r.ok) m.settle(r.reservation_id, { outcome: "completed", tokens_in: 1, tokens_out: 1, wall_ms: 1 });
  console.log(r.ok ? "ok" : r.code); done++; ledger.close();
}
"""


def test_both_sides_share_one_lock_and_one_budget(tmp_path: Path) -> None:
    file = tmp_path / "l.jsonl"
    ledger = open_ledger(file=file)
    assert node(LOCKED, str(file)) == "ledger_locked"
    ledger.close()
    head = f"import os, signal\nfrom dsi_intelligence.telemetry.ledger import LedgerError, open_ledger\nfile = {str(file)!r}\n"
    env, pipes = {**os.environ, "PYTHONPATH": str(PACKAGE / "tests")}, {"stdin": -1, "stdout": -1, "stderr": -1}
    work = [(subprocess.Popen([sys.executable, "-c", head + CONTENDER.format(me=n)], cwd=PACKAGE, env=env, **pipes), b"") for n in (1, 2)]
    for n in (3, 4):
        data = {"file": str(file), "me": n, "pools": POOLS, "big": BIG, "want": want("task.shared", own_bytes=0)}
        work.append((subprocess.Popen(node_argv(NODE_CONTENDER), **pipes), node_input(data)))
    said: list[bytes] = []
    for p, data_in in work:
        if data_in:
            p.stdin.write(data_in)
            p.stdin.close()
            p.stdin = None
    for p, _ in work:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err.decode()
        said += out.split()
    assert (said.count(b"ok"), said.count(b"budget_exceeded")) == (25, 15)
    ledger = open_ledger(file=file)
    assert sum(e["kind"] == "reserve" for e in ledger.events()) == 25
    ledger.close()
