"""python3 -m dsi_eval.benchmarks.anomaly_release SUMMARY [--scores FILE] [--baseline FILE]

Judges one version of the anomaly classifier against measurable limits (#234). SUMMARY is what `anomaly_run` printed. The
scores have to belong to the reports of that run. The result is `not_met` or `met_pending_decision`, and never a release.

A family counts as a whole, because its cases have one cause. The sets are public and were used while the classifier was
written. So a limit that is met says that nothing got worse. Only a fresh set can say how good the classifier is.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, digest, loads, pretty, seal
from ..protocol.gates import evaluate_gate
from ..protocol.values import is_count, own
from .anomaly_run import OUTPUTS, REPORT_COUNT, SCORES, expected
from .anomaly_run import SCHEMA as RUN_SCHEMA

Json = dict[str, Any]
SCHEMA = "dsi.anomaly-release-verdict/1"
CRITERIA = Path(__file__).with_name("anomaly-release.v1.json")
COLUMNS = ["recall", "precision", "false_alarm_ticks", "abstained_in_incidents", "median_delay_ticks", "longest_delay_ticks"]
_FOUND, _RIGHT, _FALSE, _LONGEST = 0, 1, 2, 5


def _share(pair: Any) -> bool:
    return isinstance(pair, list) and len(pair) == 2 and is_count(pair[0]) and is_count(pair[1]) and pair[0] <= pair[1]


def _families(scores: Any) -> dict[str, Json]:
    """{set: {family: row}}. A row that cannot be read stops everything: a guess would hide a loss."""
    if own(scores, "schema") != "dsi.anomaly-family-scores/1" or own(scores, "columns") != COLUMNS or set(scores["sets"]) != set(OUTPUTS):
        raise ValueError("scores")
    out = {name: dict(s["families"]) for name, s in scores["sets"].items()}
    for row in (r for s in out.values() for r in s.values()):
        if len(row) != len(COLUMNS) or not all(map(_share, row[:4])) or not all(x is None or is_count(x) for x in row[4:]):
            raise ValueError("scores")
    return out


def _gate(gate: Json, rows: Mapping[str, Any]) -> Json:
    """Families in which the event can happen at all. A family without an incident says nothing about incidents that were found."""
    column = {"found": _FOUND, "reported_right": _RIGHT, "false_alarm": _FALSE}[gate["metric"]]
    used = {name: row[column] for name, row in rows.items() if row[column][1]}
    counting = gate["rule"] == "rate_max"
    good = {name: n == 0 if counting else n == of for name, (n, of) in used.items()}
    found = evaluate_gate(gate, [{"case": name, "family": name, **({"count": used[name][0]} if counting else {"outcome": "pass" if ok else "fail"})} for name, ok in good.items()])
    return {**found, "families_not_clean": sorted(name for name, ok in good.items() if not ok)}


def _worse(before: Json, after: Json) -> list[str]:
    """Every family that found less, reported worse or raised more false alarms than in the accepted version. An average would hide one."""
    found = [f"family_missing:{name}" for name in before.keys() - after.keys()]
    for name in before.keys() & after.keys():
        old, new = before[name], after[name]
        for column, label in ((_FOUND, "found"), (_RIGHT, "reported_right")):
            if new[column][1] == 0 and old[column][1]:
                # No report at all is not a wrong report. What was lost then shows in `found`.
                found += [f"no_incident:{name}"] if column == _FOUND else []
            elif old[column][1] and new[column][0] * old[column][1] < old[column][0] * new[column][1]:
                found.append(f"{label}:{name}")
        if new[_FALSE][0] * max(old[_FALSE][1], 1) > old[_FALSE][0] * max(new[_FALSE][1], 1):
            found.append(f"false_alarm:{name}")
    return sorted(found)


def judge(summary: Any, scores: Any, baseline: Any, criteria: Json, reports: Mapping[str, str]) -> Json:
    """`reports` holds the digest of each report that the run reproduced."""
    held = {f"{s}/{name}": row for s, rows in _families(scores).items() if s in criteria["sets"] for name, row in rows.items()}
    everything, accepted = ({f"{s}/{n}": r for s, rows in _families(x).items() for n, r in rows.items()} for x in (scores, baseline))
    problems = []
    if own(summary, "schema") != RUN_SCHEMA or own(summary, "status") != "complete" or own(summary, "problems") != []:
        problems.append("benchmark_not_complete")
    elif own(summary, "reports") != {"expected": REPORT_COUNT, "same": REPORT_COUNT, "unrun": []}:
        problems.append("benchmark_not_complete")
    seconds = own(summary, "seconds")
    if not is_count(seconds, 1):
        problems.append("duration_not_measured")
    elif seconds > criteria["seconds"]:
        problems.append("too_slow")
    problems += [f"scores_of_another_run:{s}" for s in OUTPUTS if scores["sets"][s].get("report_digest") != reports.get(f"{s}.mad")]
    gates = [_gate(g, held) for g in criteria["families"]]
    problems += [f"{g['metric']}:{g['reason']}" for g in gates if g["status"] != "pass"]
    ticks, quiet = (sum(r[_FALSE][i] for r in held.values()) for i in (0, 1))
    if not quiet or ticks * 1_000_000 > criteria["false_alarm_ticks_per_million"] * quiet:
        problems.append("false_alarm_ticks")
    longest = max((r[_LONGEST] for r in held.values() if r[_LONGEST] is not None), default=None)
    if longest is None or longest > criteria["longest_delay_ticks"]:
        problems.append("longest_delay")
    worse = _worse(accepted, everything)
    problems += [f"worse_than_accepted:{w}" for w in worse]
    return seal(
        {
            "schema": SCHEMA,
            "status": "not_met" if problems else "met_pending_decision",
            "problems": problems,
            "open": [*(["criteria_not_accepted_by_owner"] if criteria["status"] != "accepted" else []), "sets_are_known_to_the_builders", "no_real_incident_was_tested"],
            "revision": own(summary, "revision") or None,
            "criteria_digest": digest(criteria),
            "scores_digest": digest(scores),
            "baseline_digest": digest(baseline),
            "gates": gates,
            "false_alarm_ticks": [ticks, quiet],
            "longest_delay_ticks": longest,
            "seconds": seconds if is_count(seconds) else None,
        }
    )


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m dsi_eval.benchmarks.anomaly_release")
    parser.add_argument("summary", type=Path)
    parser.add_argument("--scores", type=Path, default=SCORES, help="family scores of the version under test")
    parser.add_argument("--baseline", type=Path, default=SCORES, help="family scores of the accepted version")
    q = parser.parse_args(argv)
    try:
        summary, scores, baseline, criteria = (loads(p.read_bytes()) for p in (q.summary, q.scores, q.baseline, CRITERIA))
        reports = {f"{s}.{m}": d for s, row in expected()[0].items() for m, d in row["reports"].items()}
        result = judge(summary, scores, baseline, criteria, reports)
    except (OSError, CanonicalError, ValueError, KeyError, TypeError, AttributeError):
        sys.stderr.write("input_not_usable\n")
        return 2
    sys.stdout.write(pretty(result))
    return 0 if result["status"] == "met_pending_decision" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
