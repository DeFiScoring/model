"""python3 -m dsi_eval.benchmarks.anomaly_run LOG --revision SHA --toolchain TEXT --seconds N

Reads what `cargo test --release --locked -p dsi-anomaly -- --show-output` printed and says whether the whole anomaly
benchmark ran (#234). A debug build passes the same tests with one seed for each family and without the reports, so a
green test run alone does not show it. The expected families, outputs and reports are taken from the frozen vectors and
not from the log. The summary goes to standard output. Exit 1 means that something is missing or differs.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, digest, loads, pretty, sha256
from ..core.errors import ROOT

Json = dict[str, Any]
SCHEMA = "dsi.anomaly-benchmark-run/1"
MARK = "dsi.anomaly-benchmark/1 "
REPORT_MARK = "dsi.anomaly-extra-report/1 "
VECTORS = ROOT / "migration" / "domain" / "monitoring" / "vectors"
SCORES = ROOT / "migration" / "domain" / "monitoring" / "family-scores.v1.json"
#: Written here too, so that a vector file that lost cases cannot lower what is expected.
OUTPUTS = {"dev": 336, "evaluation": 170, "confirmation": 108, "third": 120, "fourth": 128}
METHODS = ("mad", "simple")
EXTRA_REPORTS = ("estimators", "finality", "third.ewma", "third.fixed", "third.iqr", "third.std")
REPORT_COUNT = len(OUTPUTS) * len(METHODS) + len(EXTRA_REPORTS)
_ORDER = ("first", "second", "third", "fourth")
REBUILT = [f"the_{n}_frozen_set_is_rebuilt_byte_for_byte" for n in _ORDER]
COMPARED = ["the_development_families_give_the_frozen_outputs", *(f"the_{n}_frozen_set_gives_the_frozen_outputs" for n in _ORDER)]
_FIELDS = {"set", "build", "families", "outputs_digest", "reports"}
_RESULT = re.compile(r"^test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored; \d+ measured; (\d+) filtered out", re.MULTILINE)
_PROGRAM = re.compile(r"^[ \t]+(?:Running ([^\r\n]+) \(([^\r\n]+)\)|(Doc-tests [^\r\n]+))$", re.MULTILINE)
_PASSED = re.compile(r"^test (\w+) \.\.\. ok$", re.MULTILINE)
EXTRA_TEST = "all_six_supplemental_reports_match_the_frozen_digests"
INTEGRATION_TARGETS = (
    "alert_vectors",
    "availability",
    "boundaries",
    "classify",
    "command",
    "engine",
    "evaluation",
    "guards",
    "levels",
    "limits",
    "neighbours",
    "observation",
    "order",
    "program",
    "purity",
    "random",
    "review",
    "scoring",
    "stored",
    "supplemental_reports",
    "usual",
    "waits",
)
REQUIRED_PROGRAMS = {
    "unittests src/lib.rs",
    "unittests bin/main.rs",
    "Doc-tests dsi_anomaly",
    *(f"tests/{target}.rs" for target in INTEGRATION_TARGETS),
}


def expected(vectors: Path = VECTORS, scores: Path = SCORES) -> tuple[Json, Json, Json, Json]:
    """Expected set output, vector file digests, supplemental report digests and manifest problems."""
    files = {"outputs.v1.json": vectors / "outputs.v1.json", "family-scores.v1.json": scores}
    files |= {f"sets/{name}.v1.json": vectors / "sets" / f"{name}.v1.json" for name in OUTPUTS if name != "dev"}
    body = {name: path.read_bytes() for name, path in files.items()}
    frozen = loads(body["outputs.v1.json"])
    wanted: Json = {}
    problems: Json = {}
    for name, count in OUTPUTS.items():
        if name == "dev":
            families = dict.fromkeys(loads(body["family-scores.v1.json"])["sets"]["dev"]["families"], len(frozen["dev_seeds"]))
        else:
            families = dict(Counter(c["family"] for c in loads(body[f"sets/{name}.v1.json"])["cases"]))
        outputs = frozen["sets"][name]
        if not len(outputs) == count == sum(families.values()):
            problems[name] = "vectors_lost_cases"
        wanted[name] = {"set": name, "build": "release", "families": families, "outputs_digest": digest(outputs), "reports": {m: frozen["reports"][f"{name}.{m}"] for m in METHODS}}
    covered = {f"{name}.{m}" for name in OUTPUTS for m in METHODS}
    extras = {name: frozen["reports"].get(name) for name in EXTRA_REPORTS}
    if set(frozen["reports"]) != covered.union(EXTRA_REPORTS) or any(not isinstance(d, str) or not re.fullmatch(r"[a-f0-9]{64}", d) for d in extras.values()):
        problems["reports"] = "vectors_lost_or_changed_membership"
    return wanted, {name: sha256(x) for name, x in body.items()}, extras, problems


def _lines(text: str, problems: list[str]) -> dict[str, list[Json]]:
    seen: dict[str, list[Json]] = {}
    for line in text.splitlines():
        if not line.startswith(MARK):
            continue
        try:
            row = loads(line[len(MARK) :])
        except CanonicalError:
            row = None
        if not isinstance(row, Mapping) or row.keys() != _FIELDS or row["set"] not in list(OUTPUTS):
            problems.append("line_unreadable")
        else:
            seen.setdefault(row["set"], []).append(dict(row))
    return seen


def _set_row(name: str, wanted: Json, found: Sequence[Json], problems: list[str]) -> Json:
    """One set. What the log says counts only when all of it equals what the vectors say."""
    if len(found) != 1:
        problems.append(f"{name}:{'missing' if not found else 'more_than_once'}")
    elif found[0] != wanted:
        problems += [f"{name}:{field}_differs" for field in sorted(_FIELDS) if found[0][field] != wanted[field]]
    families = found[0]["families"] if len(found) == 1 and isinstance(found[0]["families"], Mapping) else {}
    return {
        "expected_outputs": sum(wanted["families"].values()),
        "expected_families": len(wanted["families"]),
        "seen_families": len(families),
        "families_missing": sorted(wanted["families"].keys() - families.keys()),
        "expected_reports": len(wanted["reports"]),
        "same": len(found) == 1 and found[0] == wanted,
    }


def _extra_reports(log: str, expected_reports: Json, problems: list[str]) -> tuple[int, list[str]]:
    seen: dict[str, list[Json]] = {}
    for line in log.splitlines():
        if not line.startswith(REPORT_MARK):
            continue
        try:
            row = loads(line[len(REPORT_MARK) :])
        except CanonicalError:
            row = None
        if not isinstance(row, Mapping) or row.keys() != {"report", "build", "digest"} or row["report"] not in EXTRA_REPORTS:
            problems.append("supplemental_report_unreadable")
        else:
            seen.setdefault(row["report"], []).append(dict(row))
    same = 0
    for name in EXTRA_REPORTS:
        rows = seen.get(name, [])
        if not rows:
            problems.append(f"supplemental_report_missing:{name}")
        elif len(rows) != 1:
            problems.append(f"supplemental_report_repeated:{name}")
        elif rows[0] == {"report": name, "build": "release", "digest": expected_reports[name]} and expected_reports[name] is not None:
            same += 1
        else:
            problems.append(f"supplemental_report_differs:{name}")
    return same, sorted(expected_reports.keys() - seen.keys())


def check(log: str, *, revision: str, toolchain: str, seconds: int, vectors: Path = VECTORS, scores: Path = SCORES) -> Json:
    wanted, files, extras, broken = expected(vectors, scores)
    problems = [f"{name}:{why}" for name, why in broken.items()]
    passed, failed, ignored, filtered = (sum(int(r[i]) for r in _RESULT.findall(log)) for i in range(4))
    programs = list(_PROGRAM.finditer(log))
    if not passed:
        problems.append("no_test_passed")
    problems += [f"tests_{name}" for name, n in (("failed", failed), ("ignored", ignored), ("filtered", filtered)) if n]
    totals = Counter(p[1] or p[3] for p in programs)
    problems += [f"test_program_missing:{name}" for name in sorted(REQUIRED_PROGRAMS - totals.keys())]
    problems += [f"test_program_repeated:{name}" for name, count in sorted(totals.items()) if count > 1]
    ends = [*(p.start() for p in programs[1:]), len(log)] if programs else []
    sections: dict[str, str] = {}
    no_result = len(programs) != len(_RESULT.findall(log))
    for program, end in zip(programs, ends, strict=True):
        label = program[1] or program[3]
        block = log[program.end() : end]
        sections.setdefault(label, block)
        results = _RESULT.findall(block)
        if len(results) != 1:
            no_result = True
        elif label.startswith("tests/") and not int(results[0][0]):
            problems.append(f"test_program_empty:{label}")
    if no_result:
        problems.append("a_test_program_gave_no_result")
    if any(p[2] and "/release/" not in p[2] for p in programs):
        problems.append("not_a_release_build")
    evaluation = sections.get("tests/evaluation.rs", "")
    supplemental = sections.get("tests/supplemental_reports.rs", "")
    for block, names in ((evaluation, (*REBUILT, *COMPARED)), (supplemental, (EXTRA_TEST,))):
        done = Counter(_PASSED.findall(block))
        problems += [f"test_missing:{name}" for name in names if done[name] != 1]

    def markers(block: str, prefix: str) -> int:
        return sum(line.startswith(prefix) for line in block.splitlines())

    seen = _lines(log, problems)
    if markers(log, MARK) != markers(evaluation, MARK):
        problems.append("set_output_outside_evaluation")
        seen = _lines(evaluation, [])
    sets = {name: _set_row(name, want, seen.get(name, []), problems) for name, want in wanted.items()}
    if markers(log, REPORT_MARK) != markers(supplemental, REPORT_MARK):
        problems.append("supplemental_output_outside_suite")
    matched, unrun = _extra_reports(supplemental, extras, problems)
    return {
        "schema": SCHEMA,
        "status": "failed" if problems else "complete",
        "problems": problems,
        "revision": revision,
        "toolchain": toolchain,
        "seconds": seconds,
        "tests": {"passed": passed, "failed": failed, "ignored": ignored, "filtered": filtered, "programs": len(programs)},
        "outputs": {"expected": sum(OUTPUTS.values()), "same": sum(row["expected_outputs"] for row in sets.values() if row["same"])},
        "reports": {"expected": REPORT_COUNT, "same": matched + sum(row["expected_reports"] for row in sets.values() if row["same"]), "unrun": unrun},
        "sets": sets,
        "vectors_sha256": files,
    }


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m dsi_eval.benchmarks.anomaly_run")
    parser.add_argument("log", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--toolchain", required=True)
    parser.add_argument("--seconds", required=True, type=int)
    q = parser.parse_args(argv)
    try:
        log = q.log.read_text("utf-8", "replace")
    except OSError:
        sys.stderr.write("log_missing\n")
        return 1
    try:
        result = check(log, revision=q.revision, toolchain=q.toolchain, seconds=q.seconds)
    except (OSError, CanonicalError, KeyError, TypeError):
        sys.stderr.write("benchmark_vectors_unavailable\n")
        return 1
    sys.stdout.write(pretty(result))
    return 0 if result["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
