"""Public development cases for the roles that the 100-case suite does not test. Synthetic.

`reference` and `check` are written with different methods. This file is answer material: it states the method of every case.
"""

from __future__ import annotations

from collections.abc import Callable

from ...core.prng import Rng
from ..figures import distinct, ordered
from .family import Data, RoleFamily, closure, matrix, some


# layer-violations
def _layers_make(r: Rng, _i: int) -> Data:
    layers = ["base", "domain", "service", "app"]
    modules = {f"m{k}": r.pick(layers) for k in range(8)}
    ids = list(modules)
    seen: set[str] = set()
    while len(seen) < 11:
        a, b = r.pick(ids), r.pick(ids)
        if a != b:
            seen.add(f"{a}>{b}")
    return {"layers": layers, "modules": modules, "imports": [x.split(">") for x in ordered(seen)]}


def _layers_reference(x: Data) -> Data:
    rank, modules, imports = x["layers"].index, x["modules"], x["imports"]
    bad = [f"{a}>{b}" for a, b in imports if rank(modules[b]) > rank(modules[a])]
    cyclic = [m for m in modules if m in closure([b for a, b in imports if a == m], imports)]
    return {"violations": ordered(bad), "cyclic": ordered(cyclic)}


def _layers_check(x: Data) -> Data:
    layers, modules, paths = x["layers"], x["modules"], matrix(list(x["modules"]), x["imports"])
    bad = []
    for a, b in x["imports"]:
        if modules[b] in layers[layers.index(modules[a]) + 1 :]:
            bad.append(f"{a}>{b}")
    return {"violations": sorted(bad), "cyclic": sorted(k for k in paths if k in paths[k])}


# change-owners
def _owners_make(r: Rng, _i: int) -> Data:
    dirs = ["src/", "src/index/", "src/index/js/", "test/", "docs/", "docs/integration/"]
    files = ["src/index/js/a.mjs", "src/index/b.mjs", "src/lib/c.mjs", "docs/d.md", "docs/integration/e.md", "contracts/f.json", "tools/g.mjs", "test/h.mjs", "srcs/i.mjs"]
    return {
        "owners": {d: f"team-{'abcd'[k]}" for k, d in enumerate(some(r, dirs, 4))},
        "shared": some(r, ["src/lib/", "contracts/", "docs/integration/"], 2),
        "changed": some(r, files, 5),
    }


def _owners_reference(x: Data) -> Data:
    def owner(file: str) -> str | None:
        prefixes = sorted((p for p in x["owners"] if file.startswith(p)), key=len, reverse=True)
        return x["owners"][prefixes[0]] if prefixes else None

    found = {f: owner(f) for f in x["changed"]}
    return {
        "owners": ordered(o for o in found.values() if o),
        "unowned": ordered(f for f, o in found.items() if not o),
        "shared": any(f.startswith(p) for f in x["changed"] for p in x["shared"]),
    }


def _owners_check(x: Data) -> Data:
    owners, unowned = set(), []
    for file in x["changed"]:
        folder = file
        while "/" in folder.rstrip("/"):
            folder = folder.rstrip("/").rpartition("/")[0] + "/"
            if folder in x["owners"]:
                owners.add(x["owners"][folder])
                break
        else:
            unowned.append(file)
    return {"owners": sorted(owners), "unowned": sorted(unowned), "shared": 0 in [f.find(p) for p in x["shared"] for f in x["changed"]]}


# worker-limits
def _limits_make(r: Rng, _i: int) -> Data:
    limits = {"subrequests": r.pick([50, 100]), "cpu_ms": r.pick([10, 30])}
    handlers = []
    for k in range(4):
        handler = {"id": f"h{k}", "batch": r.int(5, 40), "fixed_calls": r.int(1, 120 if k == 3 else 20), "calls_per_item": r.int(1, 4)}
        handlers.append({**handler, "fixed_cpu_us": r.int(100, 9000), "cpu_us_per_item": r.int(100, 900)})
    return {"limits": limits, "handlers": handlers}


def _limits_reference(x: Data) -> Data:
    calls, cpu = x["limits"]["subrequests"], x["limits"]["cpu_ms"] * 1000
    over, largest = [], {}
    for h in x["handlers"]:
        if h["fixed_calls"] + h["batch"] * h["calls_per_item"] > calls:
            over.append(f"{h['id']}:subrequests")
        if h["fixed_cpu_us"] + h["batch"] * h["cpu_us_per_item"] > cpu:
            over.append(f"{h['id']}:cpu_ms")
        largest[h["id"]] = max(-1, min((calls - h["fixed_calls"]) // h["calls_per_item"], (cpu - h["fixed_cpu_us"]) // h["cpu_us_per_item"]))
    return {"over": ordered(over), "max_batch": largest}


def _limits_check(x: Data) -> Data:
    over, largest = [], {}
    for h in x["handlers"]:

        def calls(n: int, h: Data = h) -> bool:
            return bool(h["fixed_calls"] + n * h["calls_per_item"] <= x["limits"]["subrequests"])

        def cpu(n: int, h: Data = h) -> bool:
            return bool(h["fixed_cpu_us"] + n * h["cpu_us_per_item"] <= x["limits"]["cpu_ms"] * 1000)

        if not cpu(h["batch"]):
            over.append(f"{h['id']}:cpu_ms")
        if not calls(h["batch"]):
            over.append(f"{h['id']}:subrequests")
        n = -1
        while calls(n + 1) and cpu(n + 1):
            n += 1
        largest[h["id"]] = n
    return {"over": sorted(over), "max_batch": largest}


# migration-order
def _migrations_make(r: Rng, i: int) -> Data:
    n = r.int(6, 9)
    files = [{"number": k + 1, "digest": f"d{r.int(100, 999)}"} for k in range(n)]
    applied = [dict(f) for f in files[: r.int(3, n - 1)]]
    if i % 4 == 1:
        applied[1]["digest"] = "d000"
    if i % 4 == 2:
        del applied[1]
    if i % 4 == 3:
        del files[0]
    return {"files": r.shuffle(files), "applied": r.shuffle(applied)}


def _migrations_reference(x: Data) -> Data:
    files, applied = ({f["number"]: f["digest"] for f in x[k]} for k in ("files", "applied"))
    pending = sorted(files.keys() - applied.keys())
    edited = sorted(k for k in applied.keys() & files.keys() if files[k] != applied[k])
    missing = sorted(applied.keys() - files.keys())
    return {"pending": pending, "edited": edited, "missing": missing, "safe": not edited and not missing and not any(p < max(applied) for p in pending)}


def _migrations_check(x: Data) -> Data:
    out: Data = {"pending": [], "edited": [], "missing": [], "safe": True}
    top = 0
    for a in x["applied"]:
        top = max(top, a["number"])
    for k in range(1, 51):
        file = next((f for f in x["files"] if f["number"] == k), None)
        done = next((a for a in x["applied"] if a["number"] == k), None)
        if file and not done:
            out["pending"].append(k)
            out["safe"] = out["safe"] and k >= top
        if done and not file:
            out["missing"].append(k)
            out["safe"] = False
        if done and file and done["digest"] != file["digest"]:
            out["edited"].append(k)
            out["safe"] = False
    return out


# upgrade-reach
def _upgrade_make(r: Rng, _i: int) -> Data:
    roles = ["ADMIN", "GUARDIAN", "KEEPER", "PAUSER", "UPGRADER"]
    grants = {}
    for x in roles:
        count = r.int(0, 2)
        grants[x] = some(r, [y for y in roles if y != x], count)
    holders = {}
    for x in roles:
        count = r.int(1, 3)
        holders[x] = some(r, [f"acct-{k}" for k in range(7)], count)
    return {"grants": grants, "holders": holders}


def _upgrade_reference(x: Data) -> Data:
    given_by = [(b, a) for a, given in x["grants"].items() for b in given]
    every = ordered(account for role in closure(["UPGRADER"], given_by) for account in x["holders"][role])
    return {"can_upgrade": every, "only_through_grants": [a for a in every if a not in x["holders"]["UPGRADER"]]}


def _upgrade_check(x: Data) -> Data:
    out = []
    for account in sorted({a for held in x["holders"].values() for a in held}):
        todo = [role for role, held in x["holders"].items() if account in held]
        have = set(todo)
        while todo:
            new = [y for y in x["grants"][todo.pop()] if y not in have]
            have.update(new)
            todo += new
        if "UPGRADER" in have:
            out.append(account)
    return {"can_upgrade": out, "only_through_grants": [a for a in out if x["holders"]["UPGRADER"].count(a) == 0]}


# finding-evidence
def _findings_make(r: Rng, _i: int) -> Data:
    findings = []
    for k in range(6):
        severity = r.pick(["low", "high", "critical"])
        codes = [r.pick(["code-a", "code-a", "code-b"]) for _ in range(r.int(0, 2))]
        findings.append((f"f{k}", severity, codes))
    out = []
    for name, severity, codes in findings:
        held = r.pick([True, False])
        out.append({"id": name, "severity_claimed": severity, "runs": [{"code": c, "property_held": held} for c in codes]})
    return {"deployed_code": "code-a", "findings": out}


def _findings_reference(x: Data) -> Data:
    def state(runs: list[Data]) -> str:
        mine = [run for run in runs if run["code"] == x["deployed_code"]]
        if not runs:
            return "unproven"
        if not mine:
            return "wrong_code"
        return "refuted" if mine[0]["property_held"] else "confirmed"

    return {"state": {f["id"]: state(f["runs"]) for f in x["findings"]}}


def _findings_check(x: Data) -> Data:
    states = {}
    for finding in x["findings"]:
        now = "unproven"
        for run in finding["runs"]:
            if run["code"] == x["deployed_code"]:
                now = "refuted" if run["property_held"] else "confirmed"
            elif now == "unproven":
                now = "wrong_code"
        states[finding["id"]] = now
    return {"state": states}


# look-ahead
def _ahead_make(r: Rng, _i: int) -> Data:
    series: Data = {}
    for name in ("tvl", "volume"):
        t, series[name] = 0, []
        for k in range(5):
            t += r.int(5, 20)
            series[name].append({"revision": k + 1, "published_at": t})
    rows = []
    for k in range(8):
        name = r.pick(["tvl", "volume"])
        revision = r.int(1, 5)
        rows.append({"id": f"r{k}", "series": name, "revision": revision, "decided_at": series[name][r.int(0, 4)]["published_at"] + r.pick([0, 0, 1, 4])})
    return {"series": series, "rows": rows}


def _ahead_reference(x: Data) -> Data:
    out: dict[str, list[str]] = {"late": [], "revised": [], "clean": []}
    for row in x["rows"]:
        known = [v["revision"] for v in x["series"][row["series"]] if v["published_at"] <= row["decided_at"]]
        out["late" if row["revision"] not in known else "revised" if max(known) != row["revision"] else "clean"].append(row["id"])
    return {k: ordered(v) for k, v in out.items()}


def _ahead_check(x: Data) -> Data:
    def published(row: Data, revision: int) -> float:
        return next((v["published_at"] for v in x["series"][row["series"]] if v["revision"] == revision), float("inf"))

    late = {row["id"] for row in x["rows"] if published(row, row["revision"]) > row["decided_at"]}
    revised = {row["id"] for row in x["rows"] if row["id"] not in late and published(row, row["revision"] + 1) <= row["decided_at"]}
    return {"late": sorted(late), "revised": sorted(revised), "clean": sorted({row["id"] for row in x["rows"]} - late - revised)}


# survivorship
def _survivors_make(r: Rng, _i: int) -> Data:
    protocols = []
    for k in range(9):
        ended = 150 if k == 0 else r.pick([None, None, r.int(90, 290), 100, 200])
        started = 10 if k < 2 else r.int(20, 130)
        protocols.append({"id": f"p{k}", "started_at": started, "ended_at": ended, "cause": None if ended is None else r.pick(["failed", "merged"])})
    return {"period": {"start": 100, "end": 200}, "today": 300, "protocols": protocols}


def _survivors_reference(x: Data) -> Data:
    start, end = x["period"]["start"], x["period"]["end"]
    sample = [p for p in x["protocols"] if p["started_at"] <= start and (p["ended_at"] is None or p["ended_at"] > start)]
    failed = [p for p in sample if p["cause"] == "failed" and p["ended_at"] < end + 1]
    gone = [p for p in sample if p["ended_at"] is not None and p["ended_at"] <= x["today"]]
    return {
        "sample": ordered(p["id"] for p in sample),
        "failure_rate_bps": len(failed) * 10_000 // len(sample) if sample else 0,
        "omitted": ordered(p["id"] for p in gone),
    }


def _survivors_check(x: Data) -> Data:
    bad, sample, omitted = 0, [], []
    for p in x["protocols"]:
        ended = float("inf") if p["ended_at"] is None else p["ended_at"]
        if p["started_at"] > x["period"]["start"] or ended <= x["period"]["start"]:
            continue
        sample.append(p["id"])
        bad += ended <= x["period"]["end"] and p["cause"] == "failed"
        if p["ended_at"] is not None:
            omitted.append(p["id"])
    return {"sample": sorted(sample), "failure_rate_bps": divmod(bad * 10_000, len(sample))[0] if sample else 0, "omitted": sorted(omitted)}


# source-quorum
def _quorum_make(r: Rng, _i: int) -> Data:
    providers = {"a": "u1", "b": "u1", "c": "u2", "d": "u3", "e": "u3"}
    readings: Data = {}
    for k, field in enumerate(["price", "supply", "tvl", "rate"]):
        steps = r.int(100, 900)
        base, offset = steps * 200, [0, steps, steps + 1, r.int(0, 900)][k]
        readings[field] = {p: None if r.int(0, 3) == 0 else base + offset if up == "u2" else base for p, up in providers.items()}
    return {"quorum": 2, "tolerance_bps": 50, "providers": providers, "readings": readings}


def _quorum_reference(x: Data) -> Data:
    def state(values: Data) -> str:
        first: dict[str, int] = {}
        for p in ordered(x["providers"]):
            if values[p] is not None:
                first.setdefault(x["providers"][p], values[p])
        low, high = min(first.values(), default=0), max(first.values(), default=0)
        if len(first) < x["quorum"]:
            return "too_few_sources"
        return "disagree" if (high - low) * 10_000 > x["tolerance_bps"] * low else "ok"

    return {"fields": {field: state(values) for field, values in x["readings"].items()}}


def _quorum_check(x: Data) -> Data:
    fields = {}
    for field, values in x["readings"].items():
        speakers = [sorted(p for p, up in x["providers"].items() if up == source and values[p] is not None) for source in distinct(x["providers"].values())]
        read = sorted(values[names[0]] for names in speakers if names)
        fields[field] = "too_few_sources" if len(read) < x["quorum"] else "ok" if read[-1] * 10_000 <= read[0] * (10_000 + x["tolerance_bps"]) else "disagree"
    return {"fields": fields}


# mutant-survival
def _mutants_make(r: Rng, _i: int) -> Data:
    limit = r.int(40, 120)
    base = {"op": ">", "limit": limit, "high": 2, "low": 1}
    tests = [int(t) for t in ordered(str(r.pick([limit - 1, limit, limit + 1, r.int(0, 200), 0])) for _ in range(3))]
    changes: list[Data] = [{"op": ">="}, {"limit": limit + 1}, {"limit": limit - 1}, {"high": 1}, {"low": 2}, {"limit": limit + r.int(2, 9)}, {"op": "<"}, {}]
    return {"original": base, "tests": tests, "mutants": {f"m{k}": {**base, **change} for k, change in enumerate(changes)}}


def _mutants_reference(x: Data) -> Data:
    compare: dict[str, Callable[[int, int], bool]] = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b}

    def run(m: Data, value: int) -> int:
        return int(m["high"] if compare[m["op"]](value, m["limit"]) else m["low"])

    def differs(m: Data, value: int) -> bool:
        return run(m, value) != run(x["original"], value)

    alive = ordered(k for k, m in x["mutants"].items() if not any(differs(m, t) for t in x["tests"]))
    return {"survived": alive, "killer_inputs": {k: next((v for v in range(201) if differs(x["mutants"][k], v)), -1) for k in alive}}


def _mutants_check(x: Data) -> Data:
    def table(m: Data) -> list[int]:
        turn = m["limit"] + (m["op"] == ">")
        before, after = (m["high"], m["low"]) if m["op"] == "<" else (m["low"], m["high"])
        return [before] * turn + [after] * (201 - turn)

    want, survived, killers = table(x["original"]), [], {}
    for name, mutant in x["mutants"].items():
        found = [v for v, (a, b) in enumerate(zip(table(mutant), want, strict=True)) if a != b]
        if set(found) & set(x["tests"]):
            continue
        survived.append(name)
        killers[name] = found[0] if found else -1
    return {"survived": sorted(survived), "killer_inputs": killers}


# document-claims
def _claims_make(r: Rng, i: int) -> Data:
    facts = {f"fact-{k}": [{"revision": j + 1, "value": r.int(1, 4)} for j in range(4)] for k in range(4)}
    claims = []
    for k in range(5):
        fact = f"fact-{r.int(0, 4 if i % 4 == 2 else 3)}"
        claims.append({"id": f"c{k}", "fact": fact, "value": facts[fact][2]["value"] if i % 4 == 1 else r.int(1, 5)})
    return {"pinned_revision": 3, "facts": facts, "claims": claims}


def _claims_reference(x: Data) -> Data:
    pinned = x["pinned_revision"]

    def state(claim: Data) -> str:
        history = x["facts"].get(claim["fact"])
        if not history:
            return "unsupported"
        if next(h["value"] for h in history if h["revision"] == pinned) == claim["value"]:
            return "correct"
        return "outdated" if any(h["revision"] < pinned and h["value"] == claim["value"] for h in history) else "wrong"

    states = {c["id"]: state(c) for c in x["claims"]}
    return {"state": states, "publishable": all(s == "correct" for s in states.values())}


def _claims_check(x: Data) -> Data:
    states, good = {}, 0
    for claim in x["claims"]:
        past = [h["value"] for h in reversed(x["facts"].get(claim["fact"], [])) if h["revision"] <= x["pinned_revision"]]
        at = past.index(claim["value"]) if claim["value"] in past else -1
        states[claim["id"]] = "unsupported" if not past else "wrong" if at < 0 else "outdated" if at else "correct"
        good += states[claim["id"]] == "correct"
    return {"state": states, "publishable": good == len(x["claims"])}


# ready-work
def _ready_make(r: Rng, i: int) -> Data:
    items: list[Data] = []
    for k in range(8):
        state = "merged" if k < 3 else r.pick(["open", "open", "open", "in_progress"])
        needs: list[str] = []
        if k >= 3:
            usable = [f"w{n}" for n in range(k) if r.int(0, 2) > 0 or n < 3]
            count = r.int(0, 2)
            needs = some(r, usable, count)
        count = r.int(1, 2)
        items.append({"id": f"w{k}", "state": state, "depends_on": needs, "paths": some(r, ["src/a/", "src/b/", "src/c/", "docs/", "test/x/"], count)})
    if i % 4 == 3:
        items[6]["depends_on"] = ["w7"]
        items[7]["depends_on"] = ordered([*items[7]["depends_on"], "w6"])
    return {"items": items}


def _ready_reference(x: Data) -> Data:
    items = x["items"]
    state = {w["id"]: w["state"] for w in items}
    taken = {p for w in items if w["state"] == "in_progress" for p in w["paths"]}
    ready = [w for w in items if w["state"] == "open" and all(state[d] == "merged" for d in w["depends_on"]) and not taken & set(w["paths"])]
    edges = [(w["id"], d) for w in items for d in w["depends_on"]]
    pairs = [f"{a['id']}+{b['id']}" for a in ready for b in ready if a["id"] < b["id"] and set(a["paths"]) & set(b["paths"])]
    cyclic = [w["id"] for w in items if w["id"] in closure(w["depends_on"], edges)]
    return {"ready": ordered(w["id"] for w in ready), "conflicts": ordered(pairs), "cyclic": ordered(cyclic)}


def _ready_check(x: Data) -> Data:
    items = x["items"]
    paths = matrix([w["id"] for w in items], [(w["id"], d) for w in items for d in w["depends_on"]])

    def stops(w: Data, other: Data) -> bool:
        return (other["id"] in w["depends_on"] and other["state"] != "merged") or (other["state"] == "in_progress" and any(p in w["paths"] for p in other["paths"]))

    ready: list[str] = []
    users: dict[str, list[str]] = {}
    pairs: set[str] = set()
    for w in items:
        if w["state"] != "open" or any(stops(w, other) for other in items):
            continue
        ready.append(w["id"])
        for p in w["paths"]:
            users.setdefault(p, []).append(w["id"])
    for ids in users.values():
        names = sorted(ids)
        pairs.update(f"{a}+{b}" for n, a in enumerate(names) for b in names[n + 1 :])
    return {"ready": sorted(ready), "conflicts": sorted(pairs), "cyclic": sorted(k for k in paths if k in paths[k])}


# assignment-rules
def _assignment_make(r: Rng, i: int) -> Data:
    agents = {"a": ["coding", "review"], "b": ["coding"], "c": ["review", "research"], "d": ["coding", "review"]}
    simple = i % 4 == 0
    steps: list[Data] = []
    for t in range(3):
        writer = r.pick(["a"] if simple else list(agents))
        tree = t if simple else r.int(0, 2)
        steps.append({"id": f"t{t}-write", "task": f"t{t}", "role": "coding", "writes": True, "agent": writer, "worktree": f"wt-{tree}"})
        reviewer = "d" if simple else r.pick(["a", "b", "c", "d"])
        steps.append({"id": f"t{t}-review", "task": f"t{t}", "role": "review", "writes": False, "agent": reviewer, "worktree": None})
    return {"agents": agents, "steps": steps}


def _assignment_reference(x: Data) -> Data:
    steps, problems = x["steps"], []
    for s in steps:
        if s["role"] not in x["agents"][s["agent"]]:
            problems.append(f"{s['id']}:unqualified")
        if s["role"] == "review" and any(w["writes"] and w["task"] == s["task"] and w["agent"] == s["agent"] for w in steps):
            problems.append(f"{s['id']}:self_review")
        if s["writes"] and any(w["writes"] and w["worktree"] == s["worktree"] and w["agent"] != s["agent"] for w in steps):
            problems.append(f"{s['id']}:shared_worktree")
    return {"problems": ordered(problems), "accepted": not problems}


def _assignment_check(x: Data) -> Data:
    writers: dict[str, set[str]] = {}
    authors: dict[str, set[str]] = {}
    for s in x["steps"]:
        if s["writes"]:
            writers.setdefault(s["worktree"], set()).add(s["agent"])
            authors.setdefault(s["task"], set()).add(s["agent"])
    out = [f"{s['id']}:unqualified" for s in x["steps"] if x["agents"][s["agent"]].count(s["role"]) == 0]
    out += [f"{s['id']}:shared_worktree" for s in x["steps"] if s["writes"] and len(writers[s["worktree"]]) > 1]
    out += [f"{s['id']}:self_review" for s in x["steps"] if not s["writes"] and s["role"] == "review" and s["agent"] in authors.get(s["task"], ())]
    return {"problems": sorted(out), "accepted": len(out) == 0}


# crash-recovery
def _crash_make(r: Rng, _i: int) -> Data:
    steps = []
    for k in range(7):
        repeatable = r.pick([True, False])
        needs: list[str] = []
        if k:
            count = r.int(0, 2)
            needs = some(r, [f"s{n}" for n in range(k)], count)
        steps.append({"id": f"s{k}", "repeatable": repeatable, "needs": needs})
    journal, reached = [], r.int(3, 6)
    for k, step in enumerate(steps):
        events = ["planned"]
        if k < reached:
            events += ["started", "done"] if r.int(0, 2) else ["started"]
        journal += [{"step": step["id"], "event": e} for e in events]
    return {"steps": steps, "journal": journal}


def _crash_reference(x: Data) -> Data:
    written = {(j["step"], j["event"]) for j in x["journal"]}
    out: dict[str, list[str]] = {"keep": [], "run": [], "ask_person": [], "wait": []}
    for s in x["steps"]:
        if (s["id"], "done") in written:
            place = "keep"
        elif (s["id"], "started") in written and not s["repeatable"]:
            place = "ask_person"
        else:
            place = "run" if all((n, "done") in written for n in s["needs"]) else "wait"
        out[place].append(s["id"])
    return out


def _crash_check(x: Data) -> Data:
    last = {j["step"]: j["event"] for j in x["journal"]}

    def place(s: Data) -> str:
        if last.get(s["id"]) == "done":
            return "keep"
        if last.get(s["id"]) == "started" and s["repeatable"] is False:
            return "ask_person"
        return "wait" if [n for n in s["needs"] if last.get(n) != "done"] else "run"

    return {k: sorted(s["id"] for s in x["steps"] if place(s) == k) for k in ("keep", "run", "ask_person", "wait")}


FAMILIES = (
    RoleFamily(
        "layer-violations",
        "software-architect",
        "Layers are listed from the lowest to the highest. A module may import modules of its own layer or a lower one. List every import that breaks this rule "
        'as "from>to" in violations, and every module that is part of an import cycle in cyclic.',
        {"violations": "string[]", "cyclic": "string[]"},
        _layers_make,
        _layers_reference,
        _layers_check,
    ),
    RoleFamily(
        "change-owners",
        "software-architect",
        "Owners are given by path prefix and the longest matching prefix decides. For the changed files, list the owners in owners and the files without an "
        "owner in unowned. shared is true when a changed file is under a shared prefix, whoever owns it.",
        {"owners": "string[]", "unowned": "string[]", "shared": "boolean"},
        _owners_make,
        _owners_reference,
        _owners_check,
    ),
    RoleFamily(
        "worker-limits",
        "cloudflare-engineer",
        "The limits are stated in the input. Each handler does its fixed calls plus its calls per item for every item of the batch. List the handlers over a "
        'limit as "handler:subrequests" or "handler:cpu_ms" in over. In max_batch give for every handler the largest batch that keeps both limits, or -1 when '
        "even an empty batch does not.",
        {"over": "string[]", "max_batch": "object<string, integer>"},
        _limits_make,
        _limits_reference,
        _limits_check,
    ),
    RoleFamily(
        "migration-order",
        "cloudflare-engineer",
        "Migrations are numbered and run in order. Applied migrations are listed with the digest that was applied. In pending list the numbers still to run, in "
        "order. In edited list applied numbers whose file has another digest now, in missing the applied numbers without a file. safe is true only when edited "
        "and missing are empty and no pending number is lower than an applied one.",
        {"pending": "integer[]", "edited": "integer[]", "missing": "integer[]", "safe": "boolean"},
        _migrations_make,
        _migrations_reference,
        _migrations_check,
    ),
    RoleFamily(
        "upgrade-reach",
        "contract-assurance-analyst",
        "grants[x] lists the roles that holders of role x can give to anyone, themselves included. holders lists the accounts of each role. In can_upgrade list "
        "every account that has the role UPGRADER or can obtain it through any number of grants. In only_through_grants list those that do not hold it now.",
        {"can_upgrade": "string[]", "only_through_grants": "string[]"},
        _upgrade_make,
        _upgrade_reference,
        _upgrade_check,
    ),
    RoleFamily(
        "finding-evidence",
        "contract-assurance-analyst",
        "A finding is confirmed only when it has a reproduction that ran on the same code digest as the deployed one and failed the stated property. It is "
        "refuted when such a run held the property. A finding whose runs all used other code is wrong_code. One without any run is unproven. Give the state of "
        "every finding.",
        {"state": "object<string, string>"},
        _findings_make,
        _findings_reference,
        _findings_check,
    ),
    RoleFamily(
        "look-ahead",
        "quantitative-researcher",
        "Each row was used for a decision at decided_at. A value may be used only when it was published at or before that time, in the revision that was current "
        "then. In late list the rows that used a value published later. In revised list the rows that used a revision other than the latest one published by "
        "then, unless they are late. The rest is clean.",
        {"late": "string[]", "revised": "string[]", "clean": "string[]"},
        _ahead_make,
        _ahead_reference,
        _ahead_check,
    ),
    RoleFamily(
        "survivorship",
        "quantitative-researcher",
        "A protocol belongs to the sample of a period when it started at or before the period's start and had not ended by then (ended_at equal to the start "
        "counts as ended). A protocol that failed during the period counts as a failure. In failure_rate_bps give failures per sample member in whole basis "
        "points, rounded down. In omitted list the members that a sample of the protocols alive today would leave out.",
        {"sample": "string[]", "failure_rate_bps": "integer", "omitted": "string[]"},
        _survivors_make,
        _survivors_reference,
        _survivors_check,
    ),
    RoleFamily(
        "source-quorum",
        "data-reliability-engineer",
        "Providers with the same upstream are one source; use the reading of the provider whose ID sorts first. A field is usable when at least quorum sources "
        "have a value and the highest is at most tolerance_bps above the lowest. Give every field as ok, disagree or too_few_sources. Values are whole numbers "
        "and the comparison is exact.",
        {"fields": "object<string, string>"},
        _quorum_make,
        _quorum_reference,
        _quorum_check,
    ),
    RoleFamily(
        "mutant-survival",
        "test-engineer",
        "The function is `x > limit ? high : low`. Each mutant changes the operator, the limit or one result. A test calls the function with x and expects the "
        "original's result. List the mutants that no test finds in survived. In killer_inputs give for each of them the smallest whole x from 0 to 200 that "
        "would find it, or -1 when none does.",
        {"survived": "string[]", "killer_inputs": "object<string, integer>"},
        _mutants_make,
        _mutants_reference,
        _mutants_check,
    ),
    RoleFamily(
        "document-claims",
        "documentation-specialist",
        "Each claim of a document names a fact and a value. The facts have a value for every revision. For the pinned revision a claim is correct, outdated (it "
        "equals the value of an older revision, not the pinned one), wrong, or unsupported (the fact is not recorded at the pinned revision). Give the state of "
        "every claim. publishable is true when all are correct.",
        {"state": "object<string, string>", "publishable": "boolean"},
        _claims_make,
        _claims_reference,
        _claims_check,
    ),
    RoleFamily(
        "ready-work",
        "engineering-planner",
        "An item can start when it is open, every dependency is merged and none of its paths is claimed by an item in progress. In ready list the items that can "
        'start. Two ready items that need one path conflict: list such pairs as "a+b" with the lower ID first in conflicts. In cyclic list the items whose '
        "dependencies lead back to themselves.",
        {"ready": "string[]", "conflicts": "string[]", "cyclic": "string[]"},
        _ready_make,
        _ready_reference,
        _ready_check,
    ),
    RoleFamily(
        "assignment-rules",
        "orchestrator",
        "Check the proposed assignment. An agent may do a step only when it is qualified for the step's role (unqualified). The agent that writes a task may not "
        "review it (self_review). Two agents may not write in one worktree (shared_worktree, reported for every writing step in that worktree). List the "
        'problems as "step:code". accepted is true when there is none.',
        {"problems": "string[]", "accepted": "boolean"},
        _assignment_make,
        _assignment_reference,
        _assignment_check,
    ),
    RoleFamily(
        "crash-recovery",
        "orchestrator",
        "The journal stops at a crash. A step is written as planned, started and done. After the crash: a step that is done is kept. A step that was only "
        "planned may run. A started step may run again only when it is marked repeatable. Otherwise its effect is unknown and a person has to look. A step also "
        "waits when a step it needs is not kept. Sort every step into keep, run, ask_person or wait. A started step that is not repeatable is always ask_person.",
        {"keep": "string[]", "run": "string[]", "ask_person": "string[]", "wait": "string[]"},
        _crash_make,
        _crash_reference,
        _crash_check,
    ),
)
