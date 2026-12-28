import json
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

import state
from install import InstallError, active, health, install, problems, rollback


def commit(root: Path, text: str) -> str:
    (root / "part").write_text(text)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", text], check=True)
    return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def program(root: Path, release: Path) -> None:
    (release / "bin/dsi").write_text(f"#!/bin/sh\necho {(root / 'part').read_text()}\n")
    (release / "bin/dsi").chmod(0o755)


def broken(root: Path, release: Path) -> None:
    program(root, release)
    raise subprocess.CalledProcessError(1, "build")


class InstallTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.prefix = Path(folder.name) / "repo", Path(folder.name) / "prefix"
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.parts = {"rust": ("part", program), "go": ("absent", broken)}

    def says(self) -> str:
        return subprocess.run([str(self.prefix / "bin/dsi")], check=True, capture_output=True, text=True).stdout.strip()

    def test_installs_side_by_side_and_goes_back(self) -> None:
        one = commit(self.root, "one")
        self.assertEqual(install(self.prefix, self.root, self.parts), one)
        manifest = json.loads((self.prefix / "current/manifest.json").read_text())
        self.assertEqual((manifest["parts"], manifest["missing"], self.says()), (["rust"], ["go"], "one"))
        with self.assertRaises(InstallError):
            rollback(self.prefix)
        two = commit(self.root, "two")
        install(self.prefix, self.root, self.parts)
        self.assertEqual((self.says(), rollback(self.prefix), self.says()), ("two", one, "one"))
        self.assertEqual((rollback(self.prefix), self.says()), (two, "two"))

    def test_a_failed_build_switches_nothing_and_can_be_repeated(self) -> None:
        one = commit(self.root, "one")
        install(self.prefix, self.root, self.parts)
        two = commit(self.root, "two")
        with self.assertRaises(subprocess.CalledProcessError):
            install(self.prefix, self.root, {"rust": ("part", broken)})
        self.assertEqual((active(self.prefix), self.says()), (one, "one"))
        self.assertEqual(install(self.prefix, self.root, self.parts), two)

    def test_refuses_changes_that_are_not_committed_and_damaged_versions(self) -> None:
        one = commit(self.root, "one")
        install(self.prefix, self.root, self.parts)
        two = commit(self.root, "two")
        install(self.prefix, self.root, self.parts)
        for change in ("changed", None):
            file = self.prefix / "releases" / one / "bin/dsi"
            file.write_text(change) if change else file.unlink()
            self.assertEqual(problems(self.prefix / "releases" / one), ["changed, missing or added: bin/dsi"])
            with self.assertRaises(InstallError):
                rollback(self.prefix)
            self.assertEqual(active(self.prefix), two)
        (self.root / "part").write_text("three")
        with self.assertRaises(InstallError):
            install(self.prefix, self.root, self.parts)

    def test_health_starts_every_program_and_names_what_does_not_work(self) -> None:
        with self.assertRaises(InstallError):
            health(self.prefix)
        script = {"dsi-good": "exit 2", "dsi-crash": "kill -SEGV $$", "dsi-late": "sleep 77.125 & sleep 77.125"}

        def programs(names: list[str]) -> Callable[[Path, Path], None]:
            def build(root: Path, release: Path) -> None:
                program(root, release)
                for name in names:
                    file = release / "libexec/dsi" / name
                    file.write_text(f"#!/bin/sh\n{script[name]}\n")
                    file.chmod(0o755)

            return build

        def seen(names: list[str], text: str, parts: int = 2) -> dict[str, Any]:
            commit(self.root, text)
            both = {"go": ("part", programs(names)), "python": ("part" if parts == 2 else "absent", lambda *_: None)}
            install(self.prefix, self.root, both)
            return health(self.prefix, 0.5)

        good = seen(["dsi-good"], "one")
        self.assertEqual([r["check"] for r in good["checks"]], ["dsi", "dsi-good", "dsi tasks list", "dsi inference status"])
        self.assertTrue(good["ok"])
        bad = seen(["dsi-crash", "dsi-good", "dsi-late"], "two")
        self.assertEqual((bad["ok"], [r["check"] for r in bad["checks"] if not r["ok"]]), (False, ["dsi-crash", "dsi-late"]))
        # What a late program started is gone as well.
        left = subprocess.run(["pgrep", "-f", "sleep 77.125"], capture_output=True, text=True)
        self.assertEqual(left.stdout, "")
        part = seen(["dsi-good"], "three", parts=1)
        self.assertEqual((part["ok"], part["missing"]), (False, ["python"]))
        # A changed program is not started.
        (self.prefix / "current/bin/dsi").write_text("#!/bin/sh\n")
        changed = health(self.prefix)
        self.assertEqual((changed["ok"], changed["changed"], changed["checks"]), (False, ["changed, missing or added: bin/dsi"], []))


class StateTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.copy = Path(folder.name) / "dsi", Path(folder.name) / "copy"
        (self.home / "tasks").mkdir(parents=True)
        (self.home / "tasks/tasks.sqlite").write_bytes(b"rows")

    def test_a_copy_is_complete_and_private(self) -> None:
        self.assertEqual(state.copy(self.home, self.copy), 1)
        self.assertEqual((state.verify(self.copy), self.copy.stat().st_mode & 0o777), ([], 0o700))
        (self.copy / "tasks/tasks.sqlite").write_bytes(b"other")
        (self.copy / "new").write_bytes(b"")
        self.assertEqual(state.verify(self.copy), ["new", "tasks/tasks.sqlite"])
        self.assertEqual(state.verify(self.home), ["no manifest, so the copy is not complete"])

    def test_refusals(self) -> None:
        with self.assertRaises(state.StateError):
            state.copy(self.home, self.home / "inside")
        wal = self.home / "tasks/tasks.sqlite-wal"
        wal.write_bytes(b"newest rows")
        with self.assertRaises(state.StateError):
            state.copy(self.home, self.copy)
        self.assertFalse(self.copy.exists())
        wal.unlink()
        (self.home / "link").symlink_to("/etc")
        with self.assertRaises(state.StateError):
            state.copy(self.home, self.copy)
        (self.home / "link").unlink()
        (self.copy.parent / ".git").mkdir()
        with self.assertRaises(state.StateError):
            state.copy(self.home, self.copy)


if __name__ == "__main__":
    unittest.main()
