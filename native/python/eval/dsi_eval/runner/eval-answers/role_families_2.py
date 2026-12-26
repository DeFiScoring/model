"""More public development cases, one family each for engineering, blockchain data, protocol analysis, financial
mathematics, data reliability, security, testing and orchestration. Synthetic.

`reference` and `check` are written with different methods. This file is answer material.
"""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction
from typing import Any

from ...core.prng import Rng
from ..figures import ordered
from .family import Data, RoleFamily

Version = tuple[int, int, int]


def _version(text: str) -> Version:
    major, minor, patch = map(int, text.split("."))
    return major, minor, patch


# version-choice
def _versions_make(r: Rng, i: int) -> Data:
    drawn = [f"{r.int(1, 2)}.{r.int(0, 3)}.{r.int(0, 2)}" for _ in range(9)]
    available = r.shuffle(ordered([*drawn, "1.2.0", "1.2.1"]))
    major, minor, patch = _version(r.pick(available))
    requirements = {}
    for k in range(4):
        if i == 3 and k == 3:
            text = f"^{3 - major}.0.0"
        elif k == 0 and i == 2:
            text = f"{major}.{minor}.{patch}"
        elif k == 1 and i > 0:
            text = f"~{major}.{minor}.0"
        else:
            text = f"^{major}.{r.int(0, minor)}.{r.int(0, 1) * min(1, patch)}"
        requirements[f"pkg{k}"] = text
    return {"available": available, "requirements": requirements}


def _versions_reference(x: Data) -> Data:
    def meets(version: str, wanted: str) -> bool:
        if wanted[0] not in "^~":
            return version == wanted
        v, least = _version(version), _version(wanted[1:])
        return v >= least and v[0] == least[0] and (wanted[0] == "^" or v[1] == least[1])

    up = sorted(x["available"], key=_version)
    fit = [v for v in up if all(meets(v, q) for q in x["requirements"].values())]
    return {"chosen": fit[-1] if fit else None, "blocked_by": ordered(k for k, q in x["requirements"].items() if not meets(up[-1], q))}


def _versions_check(x: Data) -> Data:
    def code(version: str) -> int:
        major, minor, patch = _version(version)
        return major * 1_000_000 + minor * 1_000 + patch

    def span(wanted: str) -> tuple[int, int]:
        low = code(wanted.lstrip("^~"))
        width = {"^": 1_000_000, "~": 1_000}.get(wanted[0])
        return low, (low // width + 1) * width if width else low + 1

    spans = {k: span(q) for k, q in x["requirements"].items()}
    low, high = max(a for a, _ in spans.values()), min(b for _, b in spans.values())
    codes = {code(v): v for v in x["available"]}
    inside, top = [c for c in codes if low <= c < high], max(codes)
    return {"chosen": codes[max(inside)] if inside else None, "blocked_by": sorted(k for k, (a, b) in spans.items() if not a <= top < b)}


# bridge-backing
def _bridge_make(r: Rng, _i: int) -> Data:
    locks, mints = [], []
    for k in range(7):
        amount = r.int(1, 10**6) * 10**18 + r.int(0, 999)
        kind = r.int(0, 6)
        if kind != 0:
            locks.append({"id": f"msg{k}", "amount": str(amount), "confirmations": r.int(1, 11) if kind == 1 else r.int(12, 40), "removed": kind == 2})
        if kind != 3:
            mints.append({"id": f"msg{k}", "amount": str(amount + (kind == 4)), "removed": kind == 5})
    return {"min_confirmations": 12, "locks": r.shuffle(locks), "mints": r.shuffle(mints)}


def _bridge_reference(x: Data) -> Data:
    locks = {m["id"]: int(m["amount"]) for m in x["locks"] if not m["removed"] and m["confirmations"] >= x["min_confirmations"]}
    mints = {m["id"]: int(m["amount"]) for m in x["mints"] if not m["removed"]}
    return {
        "unbacked": ordered(mints.keys() - locks.keys()),
        "mismatched": ordered(k for k in mints.keys() & locks.keys() if locks[k] != mints[k]),
        "waiting": ordered(locks.keys() - mints.keys()),
        "excess": str(sum(mints.values()) - sum(locks.values())),
    }


def _bridge_check(x: Data) -> Data:
    out: dict[str, list[str]] = {"unbacked": [], "mismatched": [], "waiting": []}
    excess = 0
    for name in ordered(m["id"] for m in [*x["locks"], *x["mints"]]):
        lock = next((m for m in x["locks"] if m["id"] == name), None)
        mint = next((m for m in x["mints"] if m["id"] == name), None)
        has_lock = lock is not None and not (lock["removed"] or lock["confirmations"] < x["min_confirmations"])
        has_mint = mint is not None and not mint["removed"]
        if mint and has_mint:
            excess += int(mint["amount"])
        if lock and has_lock:
            excess -= int(lock["amount"])
        if has_mint and not has_lock:
            out["unbacked"].append(name)
        elif has_lock and not has_mint:
            out["waiting"].append(name)
        elif lock and mint and has_lock and lock["amount"] != mint["amount"]:
            out["mismatched"].append(name)
    return {**out, "excess": str(excess)}


# effective-parameters
def _parameters_make(r: Rng, i: int) -> Data:
    names = ["aaa", "bbb", "ccc", "ddd", "eee"]
    assets: Data = {}
    for n in names:
        loan = r.int(40, 75) * 100
        liquidation = loan + r.int(2, 10) * 100
        assets[n] = {"loan": loan, "liquidation": liquidation, "category": r.pick([1, 1, 2, None]), "frozen": r.int(0, 4) == 0}
    first = [n for n in names if assets[n]["category"] == 1]
    collateral = ordered(r.shuffle(names)[:3])
    borrowed = first[:1] if i == 1 and first else ordered(r.shuffle(names)[:2])
    categories = {"1": {"loan": 9000, "liquidation": 9300}, "2": {"loan": 8500, "liquidation": 8900}}
    return {"assets": assets, "categories": categories, "position": {"category": None if i == 0 else 1, "collateral": collateral, "borrowed": borrowed}}


def _parameters_reference(x: Data) -> Data:
    chosen, assets = x["position"]["category"], x["assets"]
    all_borrowed = chosen is not None and all(assets[b]["category"] == chosen for b in x["position"]["borrowed"])
    limits = {}
    for name in x["position"]["collateral"]:
        asset = assets[name]
        source = x["categories"][str(chosen)] if all_borrowed and asset["category"] == chosen else asset
        limits[name] = f"{0 if asset['frozen'] else source['loan']}/{source['liquidation']}"
    return {"limits": limits}


def _parameters_check(x: Data) -> Data:
    position, limits = x["position"], {}
    for name in position["collateral"]:
        pair = [x["assets"][name]["loan"], x["assets"][name]["liquidation"]]
        outside = {x["assets"][n]["category"] for n in (name, *position["borrowed"])} - {position["category"]}
        if position["category"] is not None and not outside:
            category = x["categories"][str(position["category"])]
            pair = [category["loan"], category["liquidation"]]
        if x["assets"][name]["frozen"]:
            pair[0] = 0
        limits[name] = "/".join(map(str, pair))
    return {"limits": limits}


# largest-remainder
def _remainder_make(r: Rng, i: int) -> Data:
    fixed = [[1, 1, 1, 0], [3, 3, 1, 1]]
    weights = fixed[i] if i < len(fixed) else [r.int(0, 9) * 7 + 1 for _ in range(4)]
    cents = r.int(100, 900) * 3 + 1 if i == 0 else r.int(1_000, 9_000_000)
    return {"total_cents": cents, "weights": dict(zip("abcd", weights, strict=True))}


def _remainder_reference(x: Data) -> Data:
    total, weights = x["total_cents"], x["weights"]
    whole = sum(weights.values())
    shares = {k: total * w // whole for k, w in weights.items()}
    left = total - sum(shares.values())
    for k in sorted(weights, key=lambda k: (-(total * weights[k] % whole), k))[:left]:
        shares[k] += 1
    return {"shares": shares, "remainder": left}


def _remainder_check(x: Data) -> Data:
    whole = sum(x["weights"].values())
    exact = {k: Fraction(x["total_cents"] * w, whole) for k, w in x["weights"].items()}
    shares = {k: share.numerator // share.denominator for k, share in exact.items()}
    cut = {k: exact[k] - shares[k] for k in sorted(exact)}
    remainder = 0
    while sum(shares.values()) < x["total_cents"]:
        best = max(cut, key=lambda k: cut[k])  # the first of equal ones, in ID order
        shares[best] += 1
        cut[best] = Fraction(0)
        remainder += 1
    return {"shares": shares, "remainder": remainder}


# series-audit
def _series_make(r: Rng, _i: int) -> Data:
    start, step, count = r.int(1, 50) * 600, 60, 9
    rows = []
    for k in range(count):
        at, value, kind = start + k * step, r.int(100, 200), r.int(0, 6)
        if kind == 0:
            continue
        rows.append({"at": at, "value": value, "arrived": at + (31 if kind == 1 else 30 if kind == 2 else r.int(1, 20))})
        if kind == 3:
            rows.append({"at": at, "value": value, "arrived": at + 45})
        if kind == 4:
            rows.append({"at": at, "value": value + 1, "arrived": at + 5})
    rows.append({"at": start + step + r.int(1, 59), "value": 1, "arrived": start + 200})
    rows.append({"at": start + count * step, "value": 1, "arrived": start + count * step + 1})
    return {"start": start, "end": start + (count - 1) * step, "step_s": step, "max_delay_s": 30, "rows": r.shuffle(rows)}


def _series_reference(x: Data) -> Data:
    grid = range(x["start"], x["end"] + 1, x["step_s"])
    rows = {t: [row for row in x["rows"] if row["at"] == t] for t in grid}
    return {
        "missing": [t for t in grid if not rows[t]],
        "off_grid": sorted({row["at"] for row in x["rows"]} - set(grid)),
        "conflicting": [t for t in grid if len({row["value"] for row in rows[t]}) > 1],
        "late": [t for t in grid if rows[t] and min(row["arrived"] for row in rows[t]) - t > x["max_delay_s"]],
    }


def _series_check(x: Data) -> Data:
    seen: dict[int, dict[str, Any]] = {}
    off: set[int] = set()
    for row in x["rows"]:
        at = row["at"]
        if at < x["start"] or at > x["end"] or (at - x["start"]) % x["step_s"]:
            off.add(at)
            continue
        s = seen.setdefault(at, {"value": row["value"], "first": row["arrived"], "clash": False})
        s["clash"] = s["clash"] or s["value"] != row["value"]
        s["first"] = min(s["first"], row["arrived"])
    missing, conflicting, late = [], [], []
    t = x["start"]
    while t <= x["end"]:
        if t not in seen:
            missing.append(t)
        else:
            conflicting += [t] * seen[t]["clash"]
            late += [t] * (seen[t]["first"] > t + x["max_delay_s"])
        t += x["step_s"]
    return {"missing": missing, "off_grid": sorted(off), "conflicting": conflicting, "late": late}


# delegated-grants
def _grants_make(r: Rng, _i: int) -> Data:
    rights, people = ["read", "write", "admin"], ["ann", "ben", "cat"]

    def few() -> list[str]:
        mixed = r.shuffle(rights)
        return ordered(mixed[: r.int(1, 3)])

    grants = []
    for k in range(7):
        holder = r.pick(people)
        given = ordered(["read", *few()]) if k < 2 else few()
        parent = None if k < 2 else "g9" if k == 6 else f"g{r.int(0, k - 1)}"
        expires = r.int(150, 300) if r.int(0, 5) else 100
        grants.append({"id": f"g{k}", "holder": holder, "rights": given, "parent": parent, "expires": expires, "revoked": k > 1 and r.int(0, 6) == 0})
    mixed = r.shuffle(grants)
    requests = [{"id": f"q{k}", "holder": r.pick(people), "right": r.pick(rights), "at": r.pick([99, 100, 149, 200])} for k in range(8)]
    return {"now": 100, "grants": mixed, "requests": requests}


def _grants_reference(x: Data) -> Data:
    by_id = {g["id"]: g for g in x["grants"]}

    def gives(name: str, at: int) -> set[str]:
        grant = by_id.get(name)
        if not grant or grant["revoked"] or at >= grant["expires"]:
            return set()
        own = set(grant["rights"])
        return own if grant["parent"] is None else own & gives(grant["parent"], at)

    allowed = [q["id"] for q in x["requests"] if any(g["holder"] == q["holder"] and q["right"] in gives(g["id"], q["at"]) for g in x["grants"])]
    return {"allowed": ordered(allowed), "dead": ordered(g["id"] for g in x["grants"] if not gives(g["id"], x["now"]))}


def _grants_check(x: Data) -> Data:
    def line(grant: Data) -> list[Data] | None:
        """This grant and every one above it, or None when one of them is missing."""
        out = [grant]
        while out[-1]["parent"] is not None:
            above = [g for g in x["grants"] if g["id"] == out[-1]["parent"]]
            if not above:
                return None
            out += above
        return out

    lines = []
    for grant in x["grants"]:
        chain = line(grant)
        if chain is None or any(g["revoked"] for g in chain):
            continue
        rights = [name for name in ("admin", "read", "write") if all(name in g["rights"] for g in chain)]
        if rights:
            lines.append((grant, min(g["expires"] for g in chain), rights))
    alive = {grant["id"] for grant, until, _rights in lines if x["now"] < until}
    allowed = set()
    for q in x["requests"]:
        for grant, until, rights in lines:
            if grant["holder"] == q["holder"] and q["at"] < until and q["right"] in rights:
                allowed.add(q["id"])
    return {"allowed": sorted(allowed), "dead": sorted({g["id"] for g in x["grants"]} - alive)}


# failure-classes
def _failures_make(r: Rng, i: int) -> Data:
    machines = ["m1", "m2", "m3"]
    broken = r.pick(machines)
    good = [m for m in machines if m != broken]
    kinds = ["stable", "flaky", "fixed", "known"] + ([] if i == 0 else ["regression", "gap"])
    usual = {"known": lambda _commit: False, "fixed": lambda commit: commit == "new", "regression": lambda commit: commit == "old"}
    runs = []
    for k in range(6):
        kind = r.pick(kinds)
        for commit in ("old", "new"):
            passes = usual.get(kind, lambda _commit: True)(commit)
            for j, machine in enumerate(good):
                if kind == "gap" and commit == "new":
                    continue
                runs.append({"test": f"t{k}", "commit": commit, "machine": machine, "passed": False if kind == "flaky" and commit == "new" and j == 1 else passes})
            runs.append({"test": f"t{k}", "commit": commit, "machine": broken, "passed": r.int(0, 2) == 0})
    return {"broken_machines": [broken], "runs": r.shuffle(runs)}


def _failures_reference(x: Data) -> Data:
    counted = [run for run in x["runs"] if run["machine"] not in x["broken_machines"]]
    names = {(True, True): "stable", (True, False): "regression", (False, True): "fixed", (False, False): "known_failure"}

    def of(test: str) -> str:
        old, new = ({run["passed"] for run in counted if run["test"] == test and run["commit"] == commit} for commit in ("old", "new"))
        if not old or not new:
            return "unknown"
        return "flaky" if len(old) > 1 or len(new) > 1 else names[old.pop(), new.pop()]

    classes = {test: of(test) for test in ordered(run["test"] for run in x["runs"])}
    return {"classes": classes, "block": any(c in ("regression", "unknown") for c in classes.values())}


def _failures_check(x: Data) -> Data:
    counts: dict[str, dict[str, list[int]]] = {}
    for run in x["runs"]:
        count = counts.setdefault(run["test"], {"old": [0, 0], "new": [0, 0]})
        if run["machine"] not in x["broken_machines"]:
            count[run["commit"]][int(run["passed"])] += 1
    # One digit per commit: 0 nothing counted, 1 only passes, 2 only failures, 3 both.
    names = {"11": "stable", "12": "regression", "21": "fixed", "22": "known_failure"}
    classes, block = {}, False
    for test in sorted(counts):
        code = "".join(str((2 if failed else 0) + (1 if passed else 0)) for failed, passed in counts[test].values())
        classes[test] = "unknown" if "0" in code else "flaky" if "3" in code else names[code]
        block = block or "0" in code or code == "12"
    return {"classes": classes, "block": block}


# budget-ledger
def _ledger_make(r: Rng, i: int) -> Data:
    budget = 500 if i == 1 else r.int(8, 14) * 100
    events = []
    for _ in range(12):
        event: Data = {"type": r.pick(["reserve", "reserve", "settle", "release"]), "task": r.pick(["t1", "t2", "t3", "t4"])}
        if event["type"] == "reserve":
            event["amount"] = r.int(1, 6) * 100
        if event["type"] == "settle":
            event["cost"] = r.int(1, 14 if i == 1 else 6) * 100 - r.int(0, 1) * 50
        events.append(event)
    return {"budget": budget, "events": events}


def _ledger_reference(x: Data) -> Data:
    held: dict[str, int] = {}
    refused, spent = [], 0
    for n, event in enumerate(x["events"]):
        task = event["task"]
        if event["type"] == "reserve":
            if task in held or event["amount"] > x["budget"] - spent - sum(held.values()):
                refused.append(n)
            else:
                held[task] = event["amount"]
        elif task not in held:
            refused.append(n)
        else:
            del held[task]
            spent += event.get("cost", 0)
    return {"refused": refused, "spent": spent, "held": sum(held.values()), "overspent": spent > x["budget"]}


def _ledger_check(x: Data) -> Data:
    def go(n: int, free: int, spent: int, held: dict[str, int], refused: Sequence[int]) -> Data:
        if n == len(x["events"]):
            return {"refused": list(refused), "spent": spent, "held": x["budget"] - spent - free, "overspent": spent > x["budget"]}
        event = x["events"][n]
        mine = held.get(event["task"])
        reserve = event["type"] == "reserve"
        if (mine is not None or free < event["amount"]) if reserve else mine is None:
            return go(n + 1, free, spent, held, (*refused, n))
        if reserve:
            return go(n + 1, free - event["amount"], spent, {**held, event["task"]: event["amount"]}, refused)
        cost = event["cost"] if event["type"] == "settle" else 0
        return go(n + 1, free + (mine or 0) - cost, spent + cost, {k: v for k, v in held.items() if k != event["task"]}, refused)

    return go(0, x["budget"], 0, {}, ())


FAMILIES = (
    RoleFamily(
        "version-choice",
        "coding-engineer",
        'Several packages need one shared library. A requirement is an exact version ("2.1.0"), a caret ("^2.1.0": the same first number and at least this '
        'version) or a tilde ("~2.1.0": the same first two numbers and at least this version). Every first number is 1 or higher. Give in chosen the highest '
        "available version that meets every requirement, or null when there is none. In blocked_by give the packages whose requirement the highest available "
        "version of all does not meet.",
        {"chosen": "string or null", "blocked_by": "string[]"},
        _versions_make,
        _versions_reference,
        _versions_check,
    ),
    RoleFamily(
        "bridge-backing",
        "blockchain-data-engineer",
        "A bridge locks tokens on chain A and mints them on chain B under the same message ID. Amounts are whole raw units, given as strings. A lock counts only "
        "when it has at least min_confirmations and is not removed by a reorganisation. A mint counts unless it is removed. In unbacked give the message IDs of "
        "counted mints without a counted lock of the same ID. In mismatched give the IDs where both count and the amounts differ. In waiting give the IDs of "
        "counted locks without a counted mint. In excess give, as a string, counted mints minus counted locks in raw units; it may be negative.",
        {"unbacked": "string[]", "mismatched": "string[]", "waiting": "string[]", "excess": "string"},
        _bridge_make,
        _bridge_reference,
        _bridge_check,
    ),
    RoleFamily(
        "effective-parameters",
        "protocol-researcher",
        "A lending market has a loan limit and a liquidation limit per asset, in basis points. It also has categories with their own two limits. A position may "
        "choose one category. The category's limits apply to a collateral asset only when the asset belongs to the chosen category and every borrowed asset "
        "belongs to it too; otherwise the asset's own limits apply. For an asset with frozen set to true, the loan limit is then replaced by 0, whichever limits "
        'apply; the liquidation limit that applies stays. For every collateral asset give the limits that apply as "loan/liquidation".',
        {"limits": "object<string, string>"},
        _parameters_make,
        _parameters_reference,
        _parameters_check,
    ),
    RoleFamily(
        "largest-remainder",
        "financial-mathematician",
        "Split total_cents over the accounts in proportion to their weights. First give each account the whole cents of its exact share, rounded down. Then give "
        "the remaining cents one at a time to the accounts with the largest cut-off fraction. On an equal fraction the account whose ID sorts first goes first. "
        "An account with weight 0 gets nothing. Use exact arithmetic. Give the cents per account in shares, and in remainder the number of cents that the second "
        "step gave out.",
        {"shares": "object<string, integer>", "remainder": "integer"},
        _remainder_make,
        _remainder_reference,
        _remainder_check,
    ),
    RoleFamily(
        "series-audit",
        "data-reliability-engineer",
        "A feed should have one row for every time from start to end, both included, in steps of step_s seconds. Times are whole seconds. Rows may arrive in any "
        "order. In missing give the expected times without a row. In off_grid give the times of rows that are not expected times. In conflicting give the "
        "expected times with two or more rows whose values differ. In late give the expected times whose earliest arrival is more than max_delay_s after the "
        "time. A repeated row with the same value is harmless. Sort every list upward and name each time once.",
        {"missing": "integer[]", "off_grid": "integer[]", "conflicting": "integer[]", "late": "integer[]"},
        _series_make,
        _series_reference,
        _series_check,
    ),
    RoleFamily(
        "delegated-grants",
        "security-reviewer",
        "A grant gives rights to its holder until expires, which is the first second at which it is no longer valid. A grant with a parent is a delegation. It "
        "gives only the rights that it names itself and that every grant above it also names, and it is valid only while it and every grant above it are valid "
        "and not revoked. A revoked grant is invalid at every time. A parent that is not in the list makes the delegation invalid. A request is allowed when its "
        "holder has at least one valid grant for that right at the time of the request. Give the IDs of the allowed requests in allowed, and the IDs of all "
        "grants that give no right at time now in dead.",
        {"allowed": "string[]", "dead": "string[]"},
        _grants_make,
        _grants_reference,
        _grants_check,
    ),
    RoleFamily(
        "failure-classes",
        "test-engineer",
        "Each test ran several times on the old commit and on the new one, on several machines. Apply the rules in this order. A run on a machine in "
        "broken_machines never counts. A test without a counted run on one of the two commits is unknown. A test with both passes and failures on the same "
        "commit is flaky. A test that passed on the old commit and failed on the new one is a regression; the other way round it is fixed. Failed on both is "
        "known_failure, passed on both is stable. Give the class of every test in classes, and in block whether the change must be blocked: true when at least "
        "one test is a regression or unknown.",
        {"classes": "object<string, string>", "block": "boolean"},
        _failures_make,
        _failures_reference,
        _failures_check,
    ),
    RoleFamily(
        "budget-ledger",
        "orchestrator",
        "Tasks reserve money from one budget, in cents. Handle the events in the given order. reserve: refused when the task already has an open reservation, or "
        "when the amount is more than the money that is free; otherwise the amount is held. Free is the budget minus everything spent and everything held. "
        "settle: closes the open reservation of the task and spends the actual cost, which may be higher than the amount held. release: closes the open "
        "reservation and spends nothing. settle and release without an open reservation are refused and change nothing. Give the numbers (index from 0) of the "
        "refused events in refused, in numeric order, the spent total in spent, the money still held in held, and in overspent whether spent is above the budget "
        "at the end.",
        {"refused": "integer[]", "spent": "integer", "held": "integer", "overspent": "boolean"},
        _ledger_make,
        _ledger_reference,
        _ledger_check,
    ),
)
