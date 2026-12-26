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
from legacy import Oracle, environment  # noqa: E402

COMMANDS = json.loads((HERE.parents[1] / "native/rust/crates/dsi-cli/commands.v1.json").read_text())["commands"]
NOTE = re.compile(r" \(not ported yet, see issue #\d+\)$|^not ported yet, see issue #\d+\n", re.M)


class Answer(NamedTuple):
    code: int
    out: str
    err: str


def run(program: list[str], argv: list[str], cwd: Path) -> Answer:
    done = subprocess.run([*program, *argv], cwd=cwd, env=environment(), stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    return Answer(done.returncode, done.stdout.decode(), done.stderr.decode())


def without_notes(text: str) -> str:
    """The help of the native program without what it says about the migration."""
    lines = [line for line in NOTE.sub("", text).splitlines() if not line.startswith("  serve ")]
    return "\n".join(lines).rstrip("\n") + "\n"


def error_code(text: str) -> str:
    """Kind and code of an error. The rest of the line is for people and can differ."""
    return ":".join(part.strip() for part in text.split("\n")[0].split(":")[:2])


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


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--legacy", type=Path, required=True)
    p.add_argument("--dsi", type=Path, required=True)
    p.add_argument("--website", type=Path, required=True)
    a = p.parse_args()
    legacy = Oracle(a.legacy.resolve()).checkout
    old, new = ["node", str(legacy / "src/cli/dsi.mjs")], [str(a.dsi.resolve())]
    names = [c["name"] for c in COMMANDS if c["legacy"]]
    with tempfile.TemporaryDirectory() as folder:
        cases = [[], ["help"], ["--help"], ["taks"], ["zzzzzz"], ["help", "taks"], ["ownership"], ["ownership", "--base", "HEAD~3"], ["ownership", "--base", "none"]]
        cases += [form for name in names for form in (["help", name], [name, "--help"])]
        cases += contract_cases(Path(folder)) + compat_cases(legacy, a.website.resolve())

        def compare(argv: list[str]) -> str | None:
            was, now = run(old, argv, legacy), run(new, argv, legacy)
            helps = not argv or "help" in argv or "--help" in argv
            text = without_notes(now.out) if helps and now.out else now.out
            same = (was.code, was.out, error_code(was.err)) == (now.code, text, error_code(now.err))
            return None if same else f"{' '.join(argv)[:120]}\n  was {was.code} {was.out[:300]!r} {was.err[:200]!r}\n  now {now.code} {now.out[:300]!r} {now.err[:200]!r}"

        with ThreadPoolExecutor(4) as pool:
            differ = [d for d in pool.map(compare, cases) if d]
    for d in differ:
        print(d)
    waiting = [c["name"] for c in COMMANDS if c["state"] == "pending"]
    refused = [n for n in waiting if run(new, [n], legacy).code == 6]
    print(f"command lines: {len(cases)}, {len(differ)} differ")
    print(f"commands: {len(names) - len(waiting)} of {len(names)} native, {len(refused)} of {len(waiting)} others refused")
    return 1 if differ or len(refused) != len(waiting) else 0


if __name__ == "__main__":
    sys.exit(main())
