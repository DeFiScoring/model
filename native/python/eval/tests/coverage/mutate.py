"""Breaks the coverage package on purpose, one change at a time, and runs its tests. A survivor is a change that no
test notices.

    python3 -m tests.coverage.mutate

It works on a copy in a temporary folder, without Node and without a website clone. Exit 1 means a survivor.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from dsi_eval.core.canonical import pretty
from dsi_eval.core.errors import ROOT

S, C, A, H = "snapshot.py", "shares.py", "aave.py", "history.py"
P, U, V, L, E = "pinned.py", "upstream.py", "verification.py", "live.py", "evidence.py"
NEEDED = ("native/python/eval/dsi_eval", "native/python/eval/tests", "evaluation/network-coverage", "test/evaluation/network-coverage", "docs/network-coverage", "contracts")  # fmt: skip
# [class, file, original text, changed text]. The original must occur exactly once.
MUTATIONS = [
    ("input", S, "(0|[1-9][0-9]{0,39})", "([0-9]{0,39})"),
    ("input", S, "if key in seen:", "if False:"),
    ("input", S, "families.setdefault(r.network, r.family) != r.family", "families.setdefault(r.network, r.family) is None"),
    ("input", S, 'if not _is_id(value["reason"]):', "if False:"),
    ("input", S, 'or r["represents"] == r["asset_id"]', ""),
    ("input", S, 'elif "represents" in r:', "elif False:"),
    ("input", S, "if any(name not in required and name not in optional for name in value):", "if False:"),
    ("input", S, 'or not is_digest(x["raw_sha256"])', ""),
    ("input", S, "or isinstance(value, bool) or not math", "or not math"),
    ("input", S, "_ID.fullmatch(value)", "_ID.match(value)"),
    ("input", C, "if any(k not in _QUERY_FIELDS for k in query):", "if False:"),
    ("input", C, 'or s["id"] in found', ""),
    ("time", S, "and r.known <= by", ""),
    ("time", S, "r.effective <= at and", ""),
    ("time", S, "at - r.effective > max_age", "at - r.effective >= max_age"),
    ("time", S, "if at - r.effective > max_age and", "if False and"),
    ("time", S, "(order(r.id), r.effective, r.revision)", "(order(r.id), r.effective)"),
    ("time", S, "(order(r.id), r.effective, r.revision)", "(order(r.id), r.revision)"),
    ("time", S, "if known < effective:", "if False:"),
    ("time", S, "if known < source.retrieved:", "if False:"),
    ("time", S, "if by < at:", "if False:"),
    ("denominator", C, "if total == 0:", "if total < 0:"),
    ("denominator", C, "    if missing:\n        gaps", "    if False:\n        gaps"),
    ("denominator", C, '    if not rows:\n        return _withheld("empty_cohort")\n', ""),
    ("denominator", C, 'if name != "all" and unclassified', "if False"),
    ("denominator", C, "lambda r: r.asset_class not in CLAIMS", "lambda r: True"),
    ("denominator", C, "lambda r: r.asset_class in NATIVE", 'lambda r: r.asset_class == "native_l1"'),
    ("arithmetic", C, "2 * rest > d or", "2 * rest >= d or"),
    ("arithmetic", C, "and q % 2 == 1", "and False"),
    ("arithmetic", C, "ratio(got + unknown, total)", "ratio(got, total)"),
    ("arithmetic", C, "or row.family in self.families", ""),
    ("arithmetic", C, "common = gcd(n, d) or 1", "common = 1"),
    ("ranking", C, "and ranked[top_n].cap == last", "and False"),
    ("ranking", C, "len(ranked) > top_n and", "True and"),
    ("ranking", C, "cap > lowest", "cap >= lowest"),
    ("ranking", C, "cap != first or", ""),
    ("ranking", C, "else min(lowest, low)", "else low"),
    ("ranking", C, "low = min(cap for _, cap in group)", "low = first"),
    ("ranking", C, "(-_cap(r), order(r.id))", "(_cap(r), order(r.id))"),
    ("ranking", C, "if len(rows) < top_n:", "if False:"),
    ("policy", C, '"admits_network": False', '"admits_network": True'),
    ("policy", C, 'bool(used) and all(s.rights in ("synthetic", "public") for s in used)', "True"),
    ("policy", E, 'record["activates_source"] is False', "True"),
    ("policy", E, 'record["combined_score"] is None', "True"),
    ("policy", E, 'if any(record["sources"][s]["rights"] == "restricted" for s in e["sources"]):', "if False:"),
    ("rounding", A, "(_word(a * b) + d - 1) // d", "_word(a * b) // d"),
    ("rounding", A, "_word(a * b + d // 2) // d", "_word(a * b) // d"),
    ("rounding", A, "(_up if directed else _half)(leg.scaled", "(_half if directed else _half)(leg.scaled"),
    ("rounding", A, "(_up if directed else _down)(balance", "(_down if directed else _down)(balance"),
    ("rounding", A, "(_down if directed else _half)(leg.scaled", "(_half if directed else _half)(leg.scaled"),
    ("rounding", A, "_half(weighted, WAD, debt) // BPS if directed else", "0 if False else"),
    ("boundary", A, "health < WAD", "health <= WAD"),
    ("boundary", A, "or (leg.threshold == 0 and not counts_zero)", ""),
    ("boundary", A, "if not leg.enabled or", "if"),
    ("boundary", A, "or x >= _LIMIT", ""),
    ("boundary", A, "weighted = _word(weighted + value * leg.threshold)", "weighted = weighted + value * leg.threshold"),
    ("boundary", A, "or leg.price <= 0", ""),
    ("boundary", A, "at - observed > max_age_s", "at - observed >= max_age_s"),
    ("boundary", A, "if known > at or", "if"),
    ("boundary", A, "or not all(whole(t, -(2**53) + 1) for t in (observed, known))", ""),
    ("boundary", A, "if known < observed:", "if False:"),
    ("history", H, "None if height > head else source(height)", "source(height)"),
    ("history", H, "first <= finalized", "first < finalized"),
    ("history", H, "if height <= head and now is None:", "if False:"),
    ("history", H, 'd["known"] <= by', "True"),
    ("history", H, "if len(values) > 1 else", "if False else"),
    ("history", H, "if len(set(changes)) != len(changes):", "if False:"),
    ("history", H, "any(len(values) > 1 for values in at.values())", "False"),
    ("history", H, "if numbered or any", "if any"),
    ("pinning", P, "if sha256(body) != wanted:", "if False:"),
    ("pinning", P, "if not target.is_relative_to(folder):", "if False:"),
    ("pinning", P, "if any(path.encode() not in tree for path in files):", "if False:"),
    ("pinning", P, 'or revision.startswith("-")', ""),
    ("pinning", P, 'if shutil.which("node") is None:\n        return "node_missing"', "if False:\n        return None"),
    ("pinning", L, "if reference is None:", "if False:"),
    ("comparison", U, "ok and distance <= _LARGEST_GAP and", "ok and"),
    ("comparison", U, 'u["entities"] == s["assets"]', "True"),
    ("comparison", U, 'ok = theirs["n"] == mine["assets"]', "ok = True"),
    ("comparison", V, "if health != _text(averaged_in(legs) if self.first_report else old.health):", "if False:"),
    ("comparison", V, 'return self.count("position", "unexplained")', "return None"),
    ("comparison", L, "(site < 1) == verdict.liquidatable", "True"),
    ("comparison", L, "if value is not _ABSENT", ""),
]


def run(folder):
    env = {k: v for k, v in os.environ.items() if k != "DSI_WEBSITE_REPO"} | {"PYTHONDONTWRITEBYTECODE": "1"}
    argv = [sys.executable, "-m", "unittest", "discover", "-f", "-s", "tests/coverage", "-t", "."]
    return subprocess.run(argv, cwd=folder / "native/python/eval", env=env, capture_output=True, timeout=300, check=False).returncode


def main():
    made, caught, survived = Counter(), Counter(), []
    with tempfile.TemporaryDirectory(prefix="dsi-mutate-") as name:
        folder = Path(name)
        for path in NEEDED:
            shutil.copytree(ROOT / path, folder / path, ignore=shutil.ignore_patterns("__pycache__"))
        if run(folder) != 0:
            raise SystemExit("the unchanged tests fail")
        for kind, file, old, new in MUTATIONS:
            path = folder / "native/python/eval/dsi_eval/coverage" / file
            text = path.read_text("utf-8")
            if text.count(old) != 1:
                raise SystemExit(f"text must occur once in {file}: {old}")
            changed = text.replace(old, new)
            compile(changed, file, "exec")  # a change that is no program would count as caught
            path.write_text(changed, "utf-8")
            code = run(folder)  # a time limit raises: that is no verdict
            path.write_text(text, "utf-8")
            made[kind] += 1
            if code:
                caught[kind] += 1
            else:
                survived.append(f"{file}: {old} -> {new}")
    sys.stdout.write(pretty({"made": dict(made), "caught": dict(caught), "survived": survived}))
    return 1 if survived else 0


if __name__ == "__main__":
    raise SystemExit(main())
