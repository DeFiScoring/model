"""Runs the native checks of a combined tree without a network, and reduces their output to counts and names."""

import json
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple

from audit import audit
from combine import combine, git, overlaps
from dsi_wire import digest, sha256
from graph import StackError, topological
from joints import joints
from report import SHOWN_BY, seal

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OFFLINE = ["unshare", "--net", sys.executable, str(HERE / "offline.py")]
LIMIT = 900.0
Counts = tuple[dict[str, int], list[str]]


class Run(NamedTuple):
    code: int | None
    out: str
    ms: int


def run(argv: Sequence[str], cwd: Path, env: Mapping[str, str], seconds: float = LIMIT, prefix: Sequence[str] = OFFLINE) -> Run:
    """One program from an argument list, with only the given variables. At its limit the whole group is stopped."""
    start = time.monotonic()
    with tempfile.TemporaryFile() as out:
        child = subprocess.Popen([*prefix, *argv], cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code: int | None = child.wait(seconds)
        except subprocess.TimeoutExpired:
            code = None
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
        out.seek(0)
        text = out.read(1 << 27).decode(errors="replace")
    return Run(code, text, round((time.monotonic() - start) * 1000))


def named(names: Sequence[str]) -> list[str]:
    """A name of a test can hold anything, so it is cut and kept to plain characters."""
    return sorted({re.sub(r"[^\x20-\x7e]", "?", n)[:200] for n in names})


def counts(passed: int, failed: int, skipped: int, names: Sequence[str] = ()) -> Counts:
    return {"passed": passed, "failed": failed, "skipped": skipped}, named(names)


def cargo(text: str) -> Counts:
    rows = re.findall(r"^test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored; \d+ measured; (\d+) filtered out", text, re.M)
    a, b, c, d = (sum(int(r[i]) for r in rows) for i in range(4))
    return counts(a, b, c + d, re.findall(r"^test (\S+) .*\.\.\. FAILED$", text, re.M))


def go(text: str) -> Counts:
    ends: dict[str, list[str]] = {"pass": [], "fail": [], "skip": []}
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("Test") and row.get("Action") in ends:
            ends[row["Action"]].append(f"{row.get('Package')} {row['Test']}")
    return counts(len(ends["pass"]), len(ends["fail"]), len(ends["skip"]), ends["fail"])


def go_passed(text: str) -> set[str]:
    """The tests that passed and never failed in the same run."""
    found: dict[str, set[str]] = {"pass": set(), "fail": set(), "skip": set()}
    for line in text.splitlines():
        if line.startswith("{"):
            row = json.loads(line)
            if row.get("Test") and row.get("Action") in found:
                found[row["Action"]].add(f"{row.get('Package')} {row['Test']}")
    return found["pass"] - found["fail"] - found["skip"]


def cargo_passed(text: str) -> set[str]:
    ends = re.findall(r"^test (\S+) .*\.\.\. (\w+)$", text, re.M)
    return {n for n, end in ends if end == "ok"} - {n for n, end in ends if end != "ok"}


PASSED = {"go-tests": go_passed, "rust-tests": cargo_passed}


def shown(log: Callable[[str], str]) -> list[str]:
    """The scenarios whose tests all passed. `log` gives the output of a check."""
    return [name for name, (check, tests) in SHOWN_BY.items() if set(tests) <= PASSED[check](log(check))]


def unittest(text: str) -> Counts:
    """One suite, or several parts of one behind each other."""
    ran = re.findall(r"^Ran (\d+) tests? in ", text, re.M)
    ends = re.findall(r"^(?:OK|FAILED)(?: \((.*)\))?$", text, re.M)
    if not ran or len(ran) != len(ends):
        return counts(0, 0, 0)
    more = [(k.strip(), int(v)) for end in ends for k, v in re.findall(r"([a-z ]+)=(\d+)", end)]
    failed = sum(v for k, v in more if k in ("failures", "errors", "unexpected successes"))
    skipped = sum(v for k, v in more if k in ("skipped", "expected failures"))
    return counts(sum(map(int, ran)) - failed - skipped, failed, skipped, re.findall(r"^(?:FAIL|ERROR): (\S+)", text, re.M))


def compared(text: str) -> Counts:
    """The lines of comparisons.py. No line at all is a failure, because nothing was compared then."""
    rows = [json.loads(x) for x in text.splitlines() if x.startswith('{"comparison"')]
    bad = [r["comparison"] for r in rows if r["passed"] is not True] if rows else ["nothing compared"]
    return counts(len(rows) - len(bad) if rows else 0, len(bad), 0, bad)


def tap(text: str) -> Counts:
    def last(key: str) -> int:
        found = re.findall(rf"^(?:#|ℹ) {key} (\d+)$", text, re.M)
        return int(found[-1]) if found else 0

    return counts(last("pass"), last("fail") + last("cancelled"), last("skipped") + last("todo"), re.findall(r"^\s*(?:not ok \d+ -|✖) (.*?)(?: \(.*)?$", text, re.M))


def junit(file: Path) -> Counts:
    if not file.exists():
        return counts(0, 0, 0)
    cases = list(ET.parse(file).getroot().iter("testcase"))  # noqa: S314
    bad = [f"{c.get('classname')} {c.get('name')}" for c in cases if c.find("failure") is not None or c.find("error") is not None]
    skipped = sum(c.find("skipped") is not None for c in cases)
    return counts(len(cases) - len(bad) - skipped, len(bad), skipped, bad)


def junit_ends(file: Path) -> tuple[set[str], set[str]]:
    """The tests that passed, and those that were skipped."""
    cases = [(f"{c.get('classname')} {c.get('name')}", {part.tag for part in c}) for c in ET.parse(file).getroot().iter("testcase")]  # noqa: S314
    return {n for n, tags in cases if not tags & {"failure", "error", "skipped"}}, {n for n, tags in cases if "skipped" in tags}


def second_run(first: Path, second: Path) -> Counts:
    """The same suite with other programs beside it. A test that was skipped only here and passed in the first run was shown there."""
    found, failed = junit(second)
    if not first.exists() or not second.exists():
        return counts(0, 0, 0)
    return {**found, "skipped": len(junit_ends(second)[1] - junit_ends(first)[0])}, failed


def harness(root: Path) -> dict[str, str]:
    """The programs that decide whether two versions agree. A branch could replace one, and a pass would say nothing."""
    files = [p for area in ("cli", "contracts", "oracle") for p in sorted((root / "migration" / area).rglob("*.py"))]
    return {p.relative_to(root).as_posix(): sha256(p.read_bytes()) for p in files}


def environment(home: Path, temporary: Path) -> dict[str, str]:
    """Caches of this user are read, so nothing has to be fetched. Every other variable stays outside."""
    user = Path.home()
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "LANG": "C.UTF-8",
        # The name of a local socket has at most 107 bytes, so this path has to be short.
        "TMPDIR": str(temporary),
        "CARGO_HOME": os.environ.get("CARGO_HOME", str(user / ".cargo")),
        "RUSTUP_HOME": os.environ.get("RUSTUP_HOME", str(user / ".rustup")),
        "CARGO_NET_OFFLINE": "true",
        "GOMODCACHE": os.environ.get("GOMODCACHE", str(user / "go/pkg/mod")),
        "GOFLAGS": "-mod=readonly",
        "GOPROXY": "off",
        "GOTOOLCHAIN": "local",
        "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", str(user / ".cache/uv")),
        "UV_PYTHON_INSTALL_DIR": os.environ.get("UV_PYTHON_INSTALL_DIR", str(user / ".local/share/uv/python")),
        "UV_OFFLINE": "1",
        "npm_config_cache": os.environ.get("npm_config_cache", str(user / ".npm")),
        "npm_config_offline": "true",
        "npm_config_ignore_scripts": "true",
    }
    home.mkdir(parents=True)
    return env


def checkout(website: Path, tree: Path, target: Path) -> Path:
    """The website at the commit of the lock. Some suites read its files, and the clone that was given stays untouched."""
    commit = json.loads((tree / "compat/website.lock.json").read_text())["product"]["commit"]
    git(tree, "clone", "--quiet", "--shared", "--no-checkout", str(website.resolve()), str(target))
    git(target, "checkout", "--quiet", "--detach", commit)
    return target


def rust_programs(tree: Path) -> list[str]:
    """The variables in which the Python tests look for a Rust program. A test without its program is skipped, and a skip is no pass."""
    text = "".join(f.read_text("utf-8") for f in sorted((tree / "native/python/tests").rglob("*.py")))
    return sorted(set(re.findall(r"\bDSI_[A-Z_]+_BIN\b", text)) - {"DSI_ENGINEERING_BIN"})  # Go, see python_with_go()


def program_of(name: str) -> str:
    """DSI_AUTHORITY_BIN is the place of dsi-authority."""
    return name.removesuffix("_BIN").replace("_", "-").lower()


class Checks:
    def __init__(self, tree: Path, work: Path, legacy: Path | None, website: Path | None) -> None:
        self.tree, self.work, self.legacy, self.website = tree, work, legacy, website
        self.temporary = tempfile.TemporaryDirectory(prefix="s", dir="/tmp")  # noqa: S108
        # Without these a suite skips its tests against the frozen version, the website or another part, and a skip is no pass.
        files = checkout(website, tree, work / "website") if website else None
        beside = {"DSI_LEGACY_REPO": legacy, "DSI_WEBSITE_REPO": files, "DSI_WEBSITE_CHECKOUT": files}
        beside |= {name: tree / "native/rust/target/debug" / program_of(name) for name in rust_programs(tree)}
        self.env = environment(work / "home", Path(self.temporary.name))
        self.env |= {"DSI_REQUIRE_NODE": "1", **{name: str(path) for name, path in beside.items() if path}}
        self.rows: list[dict[str, Any]] = []
        self.times: list[dict[str, Any]] = []

    def step(
        self, name: str, where: str, commands: Sequence[Sequence[str]], read: Callable[[str], Counts] | None = None, env: Mapping[str, str] | None = None, **more: Any
    ) -> bool:
        """A step without its directory or its input is not run, and that is no pass."""
        folder = self.tree / where
        if not folder.is_dir() or not commands:
            self.rows.append({"id": name, "outcome": "not_run", "exit_code": None})
            return False
        done = [run(c, folder, self.env if env is None else env) for c in commands]
        code = next((r.code for r in done if r.code != 0), 0)
        text = "\n".join(r.out for r in done)
        row: dict[str, Any] = {"id": name, "exit_code": code, **more}
        if read:
            row["counts"], row["failed"] = read(text)
        row["outcome"] = "failed" if code != 0 or row.get("failed") or (read and row["counts"]["failed"]) else "passed"
        self.rows.append(row)
        self.times.append({"id": name, "ms": sum(r.ms for r in done)})
        # The full text can hold data, so it stays in the work directory.
        (self.work / f"{name}.log").write_text(text)
        return bool(row["outcome"] == "passed")

    def all(self, recalculated: bool) -> None:
        python = sys.executable
        dsi = self.work / "dsi/bin/dsi"
        lock = ["cargo", "metadata", "--format-version", "1", *([] if recalculated else ["--locked"])]
        self.step("rust-lock", "native/rust", [lock])
        self.step("rust-lint", "native/rust", [["cargo", "fmt", "--check"], ["cargo", "clippy", "--locked", "--all-targets", "--", "-D", "warnings"]])
        self.step("rust-tests", "native/rust", [["cargo", "test", "--locked", "--no-fail-fast"]], cargo)
        self.step("go-lint", "native/go", [[python, "-c", GOFMT], ["go", "vet", "./..."]])
        self.step("go-tests", "native/go", [["go", "test", "-json", "./..."]], go)
        # The evaluator reads with the Python part, so its packages have to be there first.
        self.packages()
        # These use four processors together. Everything before and after them runs alone, because some tests measure time.
        with ThreadPoolExecutor(3) as pool:
            for done in [pool.submit(suite) for suite in (self.python, self.evaluator, self.typescript)]:
                done.result()
        self.step("migration-tests", ".", [[python, "-m", "unittest", "discover", "-s", "migration", "-p", "test_*.py"]], unittest)
        # The tree gets a commit here, because an installation is built from a clean checkout only.
        if recalculated:
            git(self.tree, "commit", "--quiet", "--all", "--message", "rehearse the lock")
        self.step("ledger", ".", [[python, "migration/check_legacy.py"], [python, "migration/ledger.py"]])
        programs = self.install()
        installed = programs is not None
        self.services(programs)
        self.python_with_go(programs)
        self.step("ownership", ".", [[str(dsi), "ownership"]] if installed else [])
        self.step("website-lock", ".", [[str(dsi), "compat", "verify", "--website", str(self.website)]] if installed and self.website else [])
        # Exit code 4 is an answer: the website moved after the lock was made. Such a tree is not ready to be released.
        drift = [str(dsi), "compat", "drift", "--website", str(self.website), "--rev", "HEAD"]
        self.step("website-current", ".", [drift] if installed and self.website else [])
        self.command_line(dsi if installed else None)
        peer = self.tree / "native/rust/target/release/examples/peer"
        build = ["cargo", "build", "--locked", "--release", "--manifest-path", "native/rust/Cargo.toml", "--example", "peer"]
        client = self.work / "peer-go"
        contracts = [
            build,
            ["go", "build", "-C", "migration/contracts/clients/go", "-o", str(client), "."],
            ["npm", "ci", "--prefix", "migration/contracts/clients/typescript"],
            ["npm", "run", "--prefix", "migration/contracts/clients/typescript", "check"],
            [python, "migration/contracts/generate.py", "--legacy", str(self.legacy), "--check"],
            [python, "migration/contracts/differential.py", "--legacy", str(self.legacy), "--rust", str(peer)],
            [python, "migration/contracts/interop.py", "--rust", str(peer), "--go", str(client)],
        ]
        self.step("contracts", ".", contracts if self.legacy else [])
        self.scenarios(dsi if installed else None)
        self.installed_specialist(installed, peer=peer, go_peer=client)

    def packages(self) -> None:
        self.step("python-packages", "native/python", [["uv", "sync", "--locked"]])

    def install(self) -> Path | None:
        """The folder of the installed programs. `bin/dsi` is a link to the installed version, and the other programs are beside that one."""
        prefix = self.work / "dsi"
        installed = self.step("install", ".", [[sys.executable, "migration/install.py", a, "--prefix", str(prefix)] for a in ("install", "health")])
        return (prefix / "bin/dsi").resolve().parents[1] / "libexec/dsi" if installed else None

    def installed_specialist(self, installed: bool, *, peer: Path | None = None, go_peer: Path | None = None) -> None:
        """Check the installed specialist, then compare the identities of that run in all four clients."""
        line = [
            sys.executable, str(HERE / "specialist.py"), "--prefix", str(self.work / "dsi"),
            "--commit", git(self.tree, "rev-parse", "HEAD"),
        ]
        complete = self.step("installed-specialist", ".", [line] if installed else [])
        builds: list[list[str]] = []
        if peer is None or go_peer is None:
            peer = self.tree / "native/rust/target/release/examples/peer"
            go_peer = self.work / "specialist-peer-go"
            builds = [
                ["cargo", "build", "--locked", "--release", "--manifest-path", "native/rust/Cargo.toml", "--example", "peer"],
                ["go", "build", "-C", "migration/contracts/clients/go", "-o", str(go_peer), "."],
            ]
        identity = [
            sys.executable, str(HERE / "specialist_identity.py"), "--report", str(self.work / "installed-specialist.log"),
            "--rust", str(peer), "--go", str(go_peer),
        ]
        self.step("installed-specialist-identity", ".", [*builds, identity] if complete else [])

    def command_line(self, dsi: Path | None) -> None:
        line = [sys.executable, "migration/cli/differential.py", "--legacy", str(self.legacy), "--dsi", str(dsi), "--website", str(self.website), "--all"]
        self.step("command-line", ".", [line] if dsi and self.legacy and self.website else [])

    def python_with_go(self, programs: Path | None) -> None:
        """The assistant reads indexes that the Go program builds. The frozen version refuses those, so python-tests cannot have both."""
        found = self.work / "junit-go.xml"
        env = {**{k: v for k, v in self.env.items() if k != "DSI_LEGACY_REPO"}, "DSI_ENGINEERING_BIN": str(programs and programs / "dsi-engineering")}
        line = ["uv", "run", "--no-sync", "pytest", "-q", f"--junitxml={found}"]
        self.step("python-with-go", "native/python", [line] if programs else [], lambda _: second_run(self.work / "junit.xml", found), env)

    def services(self, programs: Path | None) -> None:
        """Go with the real services of the other languages. These tests are not part of go-tests."""
        line = [sys.executable, str(HERE / "services.py"), str(programs), str(self.tree)]
        self.step("service-tests", ".", [line] if programs else [], go)

    def comparisons(self) -> None:
        """The real Rust programs against the pinned website. The evaluator's own tests use stand-ins for them."""
        examples = ["-p", "dsi-chain", "--example", "source_answers", "-p", "dsi-finance", "--example", "lending_trace"]
        build = ["cargo", "build", "--locked", "--release", "--manifest-path", "native/rust/Cargo.toml", *examples]
        line = [sys.executable, str(HERE / "comparisons.py"), "native/rust/target/release/examples", str(self.website)]
        self.step("website-comparisons", ".", [build, line] if self.website else [], compared)

    def python(self) -> None:
        found = self.work / "junit.xml"
        self.step("python-lint", "native/python", [["uv", "run", "--no-sync", "ruff", "check", "."]])
        self.step("python-tests", "native/python", [["uv", "run", "--no-sync", "pytest", "-q", f"--junitxml={found}"]], lambda _: junit(found))

    def evaluator(self) -> None:
        tests = ["uv", "run", "--no-sync", "python", str(HERE / "parts.py"), "tests"]
        self.step("evaluator-tests", "native/python/eval", [["uv", "sync", "--locked"], tests], unittest)

    def typescript(self) -> None:
        self.step("typescript-tests", "native/typescript", [["npm", "ci"], ["npm", "run", "check"]], tap)

    def scenarios(self, dsi: Path | None) -> None:
        """The scenarios of this harness, not those of the tree. Each prints one line of JSON with its name and result."""
        told: list[dict[str, Any]] = []

        def read(text: str) -> Counts:
            told.extend(json.loads(x) for x in text.splitlines() if x.startswith('{"scenario"'))
            bad = [t["scenario"] for t in told if not t["passed"]]
            return counts(len(told) - len(bad), len(bad), 0, bad)

        self.step("scenarios", ".", [[sys.executable, str(HERE / "scenarios.py"), "--dsi", str(dsi), "--checkout", str(self.tree)]] if dsi else [], read)
        inside = shown(lambda check: (self.work / f"{check}.log").read_text() if (self.work / f"{check}.log").exists() else "")
        self.rows[-1]["names"] = sorted([*inside, *(t["scenario"] for t in told if t["passed"])])


GOFMT = """import subprocess, sys
out = subprocess.run(["gofmt", "-l", "."], check=True, capture_output=True, text=True).stdout
sys.exit(out or 0)"""


def rehearse(source: Path, manifest: dict[str, Any], work: Path, legacy: Path | None = None, website: Path | None = None) -> dict[str, Any]:
    """`source` holds every commit of the manifest and is only read. Logs stay in `work`, which has to be new."""
    try:
        work.mkdir(parents=True)
    except FileExistsError:
        raise StackError("refused", "work_directory_exists") from None
    start = time.monotonic()
    # A program that cannot be cut off from the network is not started at all.
    if run(["true"], work, {"PATH": os.environ["PATH"]}).code != 0:
        raise StackError("unavailable", "no_empty_network_namespace")
    one = combine(source, work / "tree", manifest)
    other = combine(source, work / "other", manifest, topological(manifest["pulls"], last=True))
    # Everything that is read from the tree is read before code of a branch runs in it.
    found, connected = audit(work / "tree"), joints(work / "tree")
    mine, theirs = harness(ROOT), harness(work / "tree")
    checks = Checks(work / "tree", work, legacy, website)
    with checks.temporary:
        checks.all(any(m["recalculated"] for m in one["merges"]))
    merges = [{k: v for k, v in m.items() if k != "recalculated" or v} for m in one["merges"]]
    return seal(
        {
            "manifest": manifest,
            "merges": merges,
            "combined": {"commit": one["commit"], "tree": one["tree"]},
            "order_independent": one["listing"] == other["listing"],
            "overlaps": overlaps(source, manifest),
            "network": "none",
            "platform": f"{platform.system()}-{platform.machine()}-{os.cpu_count()}",
            "harness": digest(mine),
            "harness_unchanged": mine == theirs,
            "harness_differs": sorted(f for f in mine.keys() | theirs.keys() if mine.get(f) != theirs.get(f)),
            "joints": connected,
            "audit": found,
            "checks": sorted(checks.rows, key=lambda c: str(c["id"])),
        },
        {"total_ms": round((time.monotonic() - start) * 1000), "checks": checks.times},
    )
