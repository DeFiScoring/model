"""The report. Its result follows from its content, here and again for every reader.

So a part, a skipped check or an empty scenario file cannot be written down as a pass.
"""

from typing import Any

from dsi_wire import digest
from graph import StackError, manifest_problem

SCHEMA = "dsi.native-stack-rehearsal.v1"
TESTS = ("rust-tests", "go-tests", "python-tests", "python-with-go", "evaluator-tests", "typescript-tests", "service-tests", "migration-tests", "scenarios")
CHECKS = (
    "rust-lock",
    "rust-lint",
    "go-lint",
    "python-packages",
    "python-lint",
    "contracts",
    "command-line",
    "ledger",
    "install",
    "ownership",
    "website-lock",
    "website-current",
    "installed-specialist",
    "installed-specialist-identity",
    *TESTS,
)
"""A pass needs each of these. All but the first have the names of the JavaScript version."""
SCENARIOS = (
    "1-2: indexed code answers a question of dsi, with a verified citation and a scripted model",
    "1-3: approved research and indexed code answer one question with verified citations",
    "3: restricted research reaches no model under the shipped policy",
    "3: ordinary research is labelled internal and is answered under the shipped policy",
    "5: instructions inside research are data, and an unauthorized operation is refused",
    "4, 6-9: a failing test becomes a repair, an independent receipt and a draft for a person",
    "7-8: a repair runs against a store that checks the signatures of its reviewers",
    "10: a revoked passage leaves search, citations and answers, also after an earlier hit",
    "11: after a killed writer the task resumes once, and the old writer stays out",
    "12: a changed upstream interface makes the compatibility lock stale",
    "4: a GitHub issue becomes a read-only task that only the orchestrator can admit",
    "research without a score is validated without inventing one",
)
GO = "github.com/DeFiScoring/model/native/go/internal"
SHOWN_BY = {
    SCENARIOS[6]: ("go-tests", (f"{GO}/repair TestReviewsAreSignedByAPort",)),
    SCENARIOS[8]: (
        "go-tests",
        (f"{GO}/orchestration TestAKillAtEveryPointLosesNothingAndRepeatsNoWrite", f"{GO}/orchestration TestALateWorkerCannotWriteAfterItsLease"),
    ),
    SCENARIOS[10]: ("go-tests", (f"{GO}/githubsnapshot TestAGitHubIssueBecomesAReadOnlyTaskThatOnlyTheOrchestratorAdmits",)),
    SCENARIOS[11]: ("rust-tests", ("research_without_a_score_is_validated_without_inventing_one",)),
}
"""Scenarios inside one part, and the tests of that part that show them. All of these tests have to pass."""
COUNTS = ("passed", "failed", "skipped")
CLAIMS = {
    "qualification": "none",
    "review": "A person must review each pull request and decide on merging. This report approves nothing.",
    "data": "All inputs are synthetic.",
}
FAILED = ("check_failed:", "not_merged:", "audit:")


def blockers(r: dict[str, Any]) -> list[str]:
    """Everything that keeps this report from being a pass."""
    out: set[str] = set()
    manifest = r.get("manifest") or {}
    if manifest_problem(manifest):
        out.add("manifest_invalid")
    if manifest.get("scope") != "all_open":
        out.add("not_all_open_pull_requests")
    rows = r.get("merges") or []
    merges = {m["number"]: m for m in rows}
    for p in manifest.get("pulls", []):
        m, at = merges.get(p["number"]), f"#{p['number']}"
        if not m or m["outcome"] != "merged":
            out.add(f"not_merged:{at}")
        elif m["tip"] != p["tip"]:
            out.add(f"merged_another_commit:{at}")
        elif m["conflicts"]:
            out.add(f"merge_contradicts_itself:{at}")
    if not len(merges) == len(rows) == len(manifest.get("pulls", [])):
        out.add("merges_do_not_match_manifest")
    if r.get("order_independent") is not True:
        out.add("result_depends_on_merge_order")
    if r.get("network") != "none":
        out.add("checks_could_reach_a_network")
    if r.get("harness_unchanged") is not True:
        out.add("checks_differ_from_this_harness")
    checks = {c["id"]: c for c in r.get("checks") or []}
    if len(checks) != len(r.get("checks") or []):
        out.add("duplicate_check")
    out |= {f"check_missing:{x}" for x in CHECKS if x not in checks}
    for name, c in checks.items():
        counts = c.get("counts")
        if c["outcome"] not in ("passed", "failed", "not_run"):
            out.add(f"check_unknown:{name}")
        elif c["outcome"] != "passed":
            out.add(f"check_{c['outcome']}:{name}")
        elif name in TESTS and not counts:
            out.add(f"test_counts_missing:{name}")
        elif c.get("exit_code") != 0 or (counts and counts.get("failed")) or c.get("failed"):
            out.add(f"check_contradicts_itself:{name}")
        if counts:
            if any(type(counts.get(k)) is not int or counts[k] < 0 for k in COUNTS):
                out.add(f"test_counts_malformed:{name}")
                continue
            # A run that skipped a test did not show what that test shows.
            if counts["skipped"]:
                out.add(f"tests_skipped:{name}")
            if not counts["passed"]:
                out.add(f"no_test_ran:{name}")
    told = checks.get("scenarios", {}).get("names") or []
    out |= {f"scenario_missing:{s.split(':')[0][:40]}" for s in SCENARIOS if s not in told}
    problems = (r.get("audit") or {}).get("problems")
    if not isinstance(problems, list):
        out.add("audit_missing")
    else:
        out |= {f"audit:{p['code']}" for p in problems}
    return sorted(out)


def result_of(found: list[str]) -> str:
    return "rehearsal_passed" if not found else "failed" if any(b.startswith(FAILED) for b in found) else "incomplete"


def seal(content: dict[str, Any], measurements: Any = None) -> dict[str, Any]:
    """Measurements stay outside the digest, because they differ between two runs of the same input."""
    found = blockers(content)
    body = {"schema": SCHEMA, **content, "result": result_of(found), "blockers": found, "claims": CLAIMS}
    return {**body, "digest": digest(body), "measurements": measurements}


def regressions(now: dict[str, Any], before: dict[str, Any], factor: float = 1.5, least_ms: int = 2000) -> list[dict[str, Any]]:
    """Checks that take much longer than in an earlier run on the same machine. A check that is gone is no improvement."""
    if now["platform"] != before["platform"]:
        raise StackError("refused", "baseline_of_another_platform")
    times = [{"total": m["total_ms"], **{c["id"]: c["ms"] for c in m["checks"]}} for m in (now["measurements"], before["measurements"])]
    rows = [(name, old, times[0].get(name)) for name, old in sorted(times[1].items())]
    return [{"id": n, "before_ms": old, "after_ms": new} for n, old, new in rows if new is None or (new > old * factor and new - old > least_ms)]


def report_problem(r: Any) -> str | None:
    if not isinstance(r, dict) or r.get("schema") != SCHEMA:
        return "report_schema"
    if digest({k: v for k, v in r.items() if k not in ("digest", "measurements")}) != r.get("digest"):
        return "report_changed"
    found = blockers(r)
    return None if (r["blockers"], r["result"], r["claims"]) == (found, result_of(found), CLAIMS) else "result_does_not_follow"
