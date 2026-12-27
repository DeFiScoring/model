"""Rehearses the removal of JavaScript and the way back, in a copy of the repository that is deleted afterwards.

    python3 migration/rehearse.py --dsi PROGRAM

It proves the procedure, not parity: `ledger.py --complete` says whether the replacement is ready. Nothing here changes your checkout.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check_legacy import LEGACY_ROOT, SUFFIXES  # noqa: E402

NAME = ["-c", "user.name=rehearsal", "-c", "user.email=rehearsal@example.invalid", "-c", "commit.gpgsign=false"]
# Git starts a clean-up in the background after a commit. It would still write while the copy is deleted.
NAME += ["-c", "gc.auto=0", "-c", "maintenance.auto=false"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *NAME, *args], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def legacy_files(repo: Path) -> list[str]:
    paths = [p for p in git(repo, "ls-files", "-z").split("\0") if p]
    return [p for p in paths if Path(p).suffix.lower() in SUFFIXES or p.lower() in LEGACY_ROOT]


def rehearse(source: Path, dsi: Path) -> None:
    with tempfile.TemporaryDirectory() as folder:
        repo, tools = Path(folder) / "model", Path(folder) / "bin"
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", str(source), str(repo)], check=True)
        # Only Git and dsi can be started from here, so nothing can reach Node without a word.
        tools.mkdir()
        found = shutil.which("git")
        if found is None:
            raise SystemExit("git is missing")
        (tools / "git").symlink_to(found)
        (tools / "dsi").symlink_to(dsi)
        env = {"PATH": str(tools), "HOME": folder, "LC_ALL": "C"}

        def native() -> None:
            for argv in (["help"], ["ownership"]):
                subprocess.run([str(tools / "dsi"), *argv], cwd=repo, env=env, check=True, stdout=subprocess.DEVNULL)

        def check() -> int:
            return subprocess.run([sys.executable, "migration/check_legacy.py", "--cutover"], cwd=repo, capture_output=True).returncode

        start, tree = git(repo, "rev-parse", "HEAD"), git(repo, "rev-parse", "HEAD^{tree}")
        files = legacy_files(repo)
        if not files or check() == 0:
            raise SystemExit("there is no JavaScript to remove")
        native()
        print(f"start: {start}, {len(files)} legacy files")
        git(repo, "rm", "--quiet", "--", *files)
        git(repo, "commit", "--quiet", "--message", "Rehearsal: remove JavaScript")
        if check() or legacy_files(repo):
            raise SystemExit("the final path check found JavaScript after the removal")
        native()
        print("removed: the final path check passes, and dsi works with only Git beside it")
        git(repo, "revert", "--no-edit", "HEAD")
        if git(repo, "rev-parse", "HEAD^{tree}") != tree:
            raise SystemExit("the way back did not restore every file")
        native()
        print("rolled back: every file is as before")


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--dsi", type=Path, required=True)
    a = p.parse_args()
    dsi = a.dsi.resolve()
    if not os.access(dsi, os.X_OK):
        raise SystemExit("--dsi is not a program")
    rehearse(HERE.parent, dsi)


if __name__ == "__main__":
    main()
