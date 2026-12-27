"""Runs the same command lines through the frozen JavaScript version and the native dsi, and compares text and exit code.

    python3 migration/cli/differential.py --legacy CHECKOUT --dsi PROGRAM --website CLONE

Both run in the legacy checkout, so both read the same files. The website is only read.
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "oracle"))
from legacy import Oracle, call, environment  # noqa: E402

COMMANDS = json.loads((HERE.parents[1] / "native/rust/crates/dsi-cli/commands.v1.json").read_text())["commands"]
NOTE = re.compile(r" \(not ported yet, see issue #\d+\)$|^not ported yet, see issue #\d+\n", re.M)


class Answer(NamedTuple):
    code: int
    out: str
    err: str


def run(program: list[str], argv: list[str], cwd: Path, home: Path | None = None) -> Answer:
    env = environment() | ({"DSI_HOME": str(home)} if home else {})
    done = subprocess.run([*program, *argv], cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    return Answer(done.returncode, done.stdout.decode(), done.stderr.decode())


#: What a native command can do that the old version could not, exactly as its help says it.
ADDED = "|restored DIR --anchor DIR"


def without_notes(text: str) -> str:
    """The help of the native program without what it says about the migration and about new actions."""
    lines = [line for line in NOTE.sub("", text).replace(ADDED, "").splitlines() if not line.startswith("  serve ")]
    return "\n".join(lines).rstrip("\n") + "\n"


def comparable(argv: list[str], text: str) -> str:
    """Leaves out what differs on purpose. Every other byte has to be the same."""
    if argv[:1] == ["index"] and argv[1:2] in (["build"], ["update"]):
        # The digest covers the name of the program that made the index. The counts stay.
        return re.sub(r'^  "digest": "[0-9a-f]{64}",\n', "", text, flags=re.M)
    if argv[:1] == ["retrieval"]:
        # Measured milliseconds. Every score, count and row stays.
        return re.sub(r'^( +"p(?:50|95)": )[0-9.]+', r"\1-", text, flags=re.M)
    if argv[:2] == ["anomalies", "bench"] and text.startswith("{"):
        # The two versions name and measure speed, memory and the size of a snapshot in their own way. Every count and the digest of all verdicts stay.
        return json.dumps({k: v for k, v in json.loads(text).items() if k not in MEASURED}, sort_keys=True)
    if argv[:2] == ["engineer", "prepare"]:
        # The digest of the index, and the one of the dossier that names it. Every other line stays.
        return re.sub(r'^( +"(?:index_)?digest": )"[0-9a-f]{64}"', r"\1-", text, count=2, flags=re.M)
    if argv[:2] == ["engineer", "evaluate"]:
        # As above, and the digest covers the one of the index. Two measured values are new. Every count stays.
        text = re.sub(r'^  "(?:outcome_digest": "[0-9a-f]{64}"|(?:peak_rss_mb|wall_ms)": [0-9.]+),\n', "", text, flags=re.M)
        return re.sub(r'^( +"(?:max|p50|p95)": )[0-9.]+', r"\1-", text, flags=re.M)
    if argv[:2] == ["operations", "evaluate"]:
        # Milliseconds and memory. With the test authority the old version makes new keys for each run, so its digest is never the same.
        # Go waits for a late request before it rolls back. Of the random workflows this first changes the seventh, so with six the digest
        # is compared, and with twenty only everything else. A Go test holds the list of the workflows that differ.
        if "test" in argv or "20" in argv:
            text = re.sub(r'^  "outcome_digest": "[0-9a-f]{64}",\n', "", text, flags=re.M)
        return re.sub(r'^( +"(?:max|p50|p95|total|peak_rss_mb)": )[0-9.]+', r"\1-", text, flags=re.M)
    return text


def error_code(text: str) -> tuple[str, str]:
    """Kind and code of an error. The rest of the line is for people and can differ."""
    kind, _, rest = text.split("\n")[0].partition(":")
    return kind, rest.split(":")[0].strip()


def same_error(was: str, now: str) -> bool:
    """Node itself wrote some of the old texts. They hold a sentence and no code, and then only the kind counts."""
    old, new = error_code(was), error_code(now)
    return old == new or (old[0] == new[0] and " " in old[1])


def contract_cases(folder: Path) -> list[list[str]]:
    """Every contract with its own sample, with that of another one, and with a file that is no JSON."""
    samples = json.loads((HERE.parent / "contracts/vectors/contracts.v1.json").read_text())["samples"]
    (folder / "bad.json").write_text("{")
    out = [["contract"], ["contract", "nope", "x"], ["contract", "task", str(folder / "none.json")]]
    legacy = [name for name in samples if not name.startswith(("process-", "exact", "cli-"))]
    for name in legacy:
        file = folder / f"{name}.json"
        file.write_text(json.dumps(samples[name]))
        out += [["contract", name, str(folder / "bad.json")], *(["contract", other, str(file)] for other in {name, legacy[0], legacy[-1]})]
    return out


def compat_cases(legacy: Path, website: Path) -> list[list[str]]:
    lock = json.loads((legacy / "compat/website.lock.json").read_text())
    base = lock["product"]["commit"]
    later = subprocess.run(["git", "-C", str(website), "rev-list", "HEAD", f"^{base}"], capture_output=True, text=True, check=True).stdout.split()
    revisions = [base, *later[:: max(1, len(later) // 6)]]
    paths = [*lock["artifacts"], "not/in/the/lock", "../outside"]
    clone = ["--website", str(website)]
    return [
        ["compat"], ["compat", "other"], ["compat", "gate"], ["compat", "verify"], ["compat", "drift", *clone], ["compat", "drift", "--rev", "none", *clone],
        ["compat", "gate", *paths], ["compat", "gate", "--rev", base, "--rev", base, *clone, paths[0]], ["compat", "verify", *clone],
        *(["compat", "drift", "--rev", rev, *clone] for rev in revisions),
        *(["compat", "gate", "--rev", rev, *clone, *paths] for rev in (revisions[0], revisions[-1])),
    ]  # fmt: skip


def commit(repo: Path, files: dict[str, str]) -> str:
    """Adds files to a repository. The dates are fixed, so both versions see the same IDs."""
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    env = environment() | {"GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}
    if not repo.exists():
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True, env=env)
    return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def small_repository(folder: Path) -> tuple[str, str]:
    repo, first = folder / "repo", "export function twice(n) {\n  return n * 2;\n}\n"
    using = 'import { twice } from "./a.mjs";\nexport const four = twice(2);\n'
    one = commit(repo, {"src/a.mjs": first, "src/b.mjs": using, "README.md": "# Small\n"})
    return one, commit(repo, {"src/a.mjs": first.replace("n * 2", "n + n"), "src/c.ts": "export type Pair = [number, number];\n"})


def verdicts(folder: Path) -> list[Path]:
    """Recorded results of a synthetic CI run. Only the first one is accepted."""
    head, required = "a" * 40, [{"name": "check", "workflow": "ci"}]
    texts = ["not ok 3 - adds\n    at src/a.mjs:3:1", "npm error code ERESOLVE", "getaddrinfo ENOTFOUND host.example", "nothing to see"]
    given = [("passed", head, "pull_request", texts[3])] + [("failed", head, "pull_request", t) for t in texts]
    given += [(s, head, "pull_request", texts[0]) for s in ("canceled", "skipped", "pending")] + [("passed", "b" * 40, "pull_request", ""), ("passed", head, "push", "")]
    out = []
    for n, (state, sha, event, text) in enumerate(given):
        check = {"name": "check", "workflow": "ci", "state": state, "attempt": 1, "run_id": 7}
        log = {"check": "check", "workflow": "ci", "text": text}
        ci = {"sha": sha, "event": event, "gaps": [], "checks": [check], "mixed_outcomes": []}
        out.append(folder / f"ci-{n}.json")
        out[-1].write_text(json.dumps({"head": head, "required": required, "ci": ci, "logs": [log], "tree": ["src/a.mjs"]}))
    out.append(folder / "ci-none.json")
    out[-1].write_text(json.dumps({"head": head, "required": required}))
    return out


ANOMALIES = ("quiet", "stale_feed", "conflicting_sources", "market_jump", "reorganization", "late_correction", "unit_change", "near_zero", "dark")
MEASURED = {"seconds", "tenth_seconds", "nanoseconds", "records_per_second", "peak_rss_mb", "peak_retained_mb", "snapshot_bytes"}
FIXTURES = "src/engineering/app/evaluation/fixtures.mjs"
FAMILIES = ("kv_cache", "d1_migration", "typescript_javascript")


def prepared(oracle: Oracle, folder: Path) -> list[list[list[str]]]:
    """Requests for synthetic repositories of the old version: a new index, the stored one, and a base that has moved."""
    asked = [call(FIXTURES, name, *args) for f in FAMILIES for name, args in (("filesOf", [f]), ("backlogOf", [f]), ("ownershipOf", []))]
    out, answers = [], iter(oracle.ask(asked))
    for family in FAMILIES:
        files, backlog, ownership = next(answers), next(answers), next(answers)
        repo = folder / f"engineer-{family}"
        base = commit(repo, files)
        given = {"request": oracle.ask([call(FIXTURES, "requestOf", family, base)])[0], "backlog": backlog, "ownership": ownership}
        for name, value in given.items():
            (folder / f"{family}-{name}.json").write_text(json.dumps(value))
        argv = ["engineer", "prepare", "--repo", str(repo), "--name", "example/workshop"]
        argv += [x for name in given for x in (f"--{name}", str(folder / f"{family}-{name}.json"))]
        moved = commit(repo, {"src/more.mjs": "export const more = 1;\n"})
        out.append([[*argv, "--head", base], [*argv, "--head", base], [*argv, "--head", moved]])
    return out


def stories(folder: Path) -> list[list[list[str]]]:
    """Command lines that belong together. Each list starts with an empty private directory."""
    one, two = small_repository(folder)
    repo = ["--repo", str(folder / "repo"), "--name", "example/small", "--rev", two]
    (folder / "bad.json").write_text("{")
    (folder / "empty.json").write_text("{}")
    (folder / "none").mkdir()
    bad, empty = str(folder / "bad.json"), str(folder / "empty.json")
    backlog = ["--backlog", str(HERE / "backlog.v1.json"), "--at", "2027-02-05T00:00:00Z"]
    index = [["index", "build", *repo], ["index", "build", *repo], ["index", "find", *repo, "twice"], ["index", "find", *repo, "nothing"]]
    index += [["index", "impact", *repo, "src/a.mjs"], ["index", "impact", *repo, "--from", one], ["index", "cite", *repo, "src/a.mjs"], ["index", "cite", *repo, "gone"]]
    return [
        index,
        [["index", "update", *repo, "--from", one], ["index", "find", *repo, "Pair"]],
        [["index", "find", *repo, "twice"], ["index", "build", *repo[:-1], "none"]],
        [["inference", "status"], ["inference", "stop"], ["inference", "status"], ["inference", "enable"], ["inference", "status"]],
        [["intake", "status"], ["intake", "review"], ["intake", "discover", str(folder / "none")], ["intake", "history", "x"], ["intake", "decide", bad]],
        [["intake", "import", str(folder / "none")], ["intake", "register", empty], ["intake", "status"]],
        [["release", "prepare", empty, "--at", "2026-01-01T00:00:00Z"], ["release", "prepare", bad, "--at", "2026-01-01T00:00:00Z"], ["release", "prepare", empty]],
        [["research", action, empty, "--at", "2026-01-01T00:00:00Z"] for action in ("check", "maintain", "plan")],
        [["research", "plan", empty, empty, "--at", "2026-01-01T00:00:00Z"], ["research", "check", empty, "--at", "now"]],
        [["route", "--kind", kind] for kind in ("summary", "repair", "explain", "code", "nope")],
        [["route", "--kind", "explain", "--risk", "high"], ["route", "--kind", "explain", "--classification", "secret"], ["route", "--kind", "explain", "--context", "-1"]],
        [["ask", "--revision", two, "--release", "none", "--path", "README.md", "What is this?"], ["ask", "--revision", "x", "--release", "none", "y"]],
        [["retrieval", "scenarios"]], [["retrieval", "independent"]], [["retrieval", "bench"]], [["retrieval", "bench", "--rows"]],
        [["authority", "explain", code] for code in ("policy_expired", "session_not_open", "nope")],
        [["authority", "check-policy", bad], ["authority", "check-policy", empty], ["authority", "status"]],
        [["github", "check", "--request", empty], ["github", "record", "--request", bad], ["github", "packet", "--request", empty]],
        *([["plan", action, *form]] for action in ("records", "report", "schedule", "changes") for form in (backlog, [*backlog, "--markdown"])),
        *([["plan", "spec", *form]] for form in ([*backlog, "--issue", "3"], ["--title", "One title", "--kind", "bug"], ["--title", "One title", "--markdown"])),
        *([["plan", "related", *backlog, "--issue", n]] for n in ("3", "99", "x")),
        [["plan", "records", *backlog, "issues"], ["plan", "schedule", *backlog, "--writers", "1"], ["plan", "schedule", *backlog, "--writers", "0"]],
        [["plan", "history", *repo], ["plan", "history"], ["plan", "impact", *repo, "src/a.mjs"], ["plan", "impact", *repo], ["plan", "report", "--backlog", bad]],
        [["tasks", "list"], ["tasks", "show", "task.none"], ["tasks", "cancel", "task.none"], ["tasks", "cancel", "task.none", "--actor", "owner"], ["tasks", "list"]],
        [["tasks", "profile", work, *write] for work in ("architecture", "python-implementation", "nope") for write in ([], ["--write"])],
        [["repair", "--repo", str(folder / "repo")], ["repair", *repo[:4], "--base", two, "--test", "gone.test.mjs", "--write", "src/"]],
        [["engineer", "families"], *(["engineer", "template", f] for f in ("d1_migration", "nope")), ["engineer", "template"], ["engineer", "check", "--request", empty]],
        [["engineer", "check"], ["engineer", "check", "--request", bad], ["engineer", "prepare", "--request", empty]],
        [["engineer", "prepare", *repo[:4], "--head", two, "--request", empty]],
        [["engineer", "evaluate", "--part", part] for part in ("1/24", "2/24", "0/1", "3/2")] + [["engineer", "evaluate", "--only", "no-such-one"]],
        [["anomalies", "families"], *(["anomalies", "run", f] for f in ANOMALIES), ["anomalies", "run", "nope"], ["anomalies", "run"], ["anomalies", "replay", bad]],
        [["anomalies", "run", ANOMALIES[0], "--seed", "dev-2"], ["anomalies", "replay", empty], ["anomalies", "bench", "--events", "9"]],
        [["anomalies", "bench", "--events", "2000", *more] for more in ([], ["--restarts", "2"], ["--baseline"])],
        [["operations", "states"], ["operations", "states", "x"], ["operations", "ci"], ["operations", "ci", "--input", bad], ["operations", "ci", "--input", empty]],
        [["operations", "ci", "--input", str(file)] for file in verdicts(folder)],
        [["operations", "evaluate", "--variants", "1", "--random", "6"]],
        [["operations", "evaluate", "--variants", "1", "--random", "20", *more] for more in ([], ["--authority", "test"], ["--authority", "x"], ["--random", "x"])],
        *([[name], [name, "nope"], [name, "--nope"], [name, "--nope=1", "x"]] for name in NATIVE),
    ]  # fmt: skip


NATIVE = [c["name"] for c in COMMANDS if c["legacy"] and c["state"] == "native" and c["name"] not in ("contract", "compat", "ownership")]


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--legacy", type=Path, required=True)
    p.add_argument("--dsi", type=Path, required=True)
    p.add_argument("--website", type=Path, required=True)
    p.add_argument("--all", action="store_true", help="fail when the program of a native command is not installed beside dsi")
    a = p.parse_args()
    oracle = Oracle(a.legacy.resolve())
    legacy = oracle.checkout
    old, new = ["node", str(legacy / "src/cli/dsi.mjs")], [str(a.dsi.resolve())]
    names = [c["name"] for c in COMMANDS if c["legacy"]]
    programs = a.dsi.resolve().parent.parent / "libexec/dsi"
    ready = {c["name"]: c["program"] == "dsi" or (programs / c["program"]).exists() for c in COMMANDS if c["legacy"] and c["state"] == "native"}
    absent = [name for name, here in ready.items() if not here]
    # The synthetic questions of this command are in the checkout of the Python part, and not in an installed package.
    beside = {"retrieval": HERE.parent.parent}
    with tempfile.TemporaryDirectory() as folder:
        cases = [[], ["help"], ["--help"], ["taks"], ["zzzzzz"], ["help", "taks"], ["ownership"], ["ownership", "--base", "HEAD~3"], ["ownership", "--base", "none"]]
        cases += [form for name in names for form in (["help", name], [name, "--help"])]
        cases += contract_cases(Path(folder)) + compat_cases(legacy, a.website.resolve())

        def compare(argv: list[str], homes: tuple[Path, Path] | None = None) -> str | None:
            was, now = run(old, argv, legacy, homes and homes[0]), run(new, argv, beside.get(argv[0] if argv else "", legacy), homes and homes[1])
            helps = not argv or "help" in argv or "--help" in argv
            text = without_notes(now.out) if helps and now.out else now.out
            same = (was.code, comparable(argv, was.out)) == (now.code, comparable(argv, text)) and same_error(was.err, now.err)
            return None if same else f"{' '.join(argv)[:120]}\n  was {was.code} {was.out[:300]!r} {was.err[:200]!r}\n  now {now.code} {now.out[:300]!r} {now.err[:200]!r}"

        def follow(item: tuple[int, list[list[str]]]) -> list[str | None]:
            number, story = item
            homes = (Path(folder) / f"old-{number}", Path(folder) / f"new-{number}")
            return [compare(argv, homes) for argv in story]

        # A command without its program is refused, and the last lines below count that.
        told = [story for story in stories(Path(folder)) + prepared(oracle, Path(folder)) if story[0][0] in NATIVE and story[0][0] not in absent]
        with ThreadPoolExecutor(4) as pool:
            differ = [d for d in pool.map(compare, cases) if d]
            differ += [d for found in pool.map(follow, enumerate(told)) for d in found if d]
    for d in differ:
        print(d)
    waiting = [c["name"] for c in COMMANDS if c["state"] == "pending"]
    refused = [n for n in waiting + absent if run(new, [n], legacy).code == 6]
    print(f"command lines: {len(cases) + sum(map(len, told))}, {len(differ)} differ")
    print(f"commands: {len(names) - len(waiting)} of {len(names)} native, {len(absent)} of them without their program here: {' '.join(absent) or 'none'}")
    print(f"refused: {len(refused)} of {len(waiting) + len(absent)} that cannot run here")
    return 1 if differ or len(refused) != len(waiting) + len(absent) or (a.all and absent) else 0


if __name__ == "__main__":
    sys.exit(main())
