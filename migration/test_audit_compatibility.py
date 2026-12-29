import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from cli.audit_compatibility import audit, classify


class AuditTest(unittest.TestCase):
    def test_synthetic_dual_revision_reader_contract(self) -> None:
        old: dict[str, Any] = {"$schema": "urn:fixture", "type": "object", "properties": {"anchor": {"type": "string"}}, "required": ["anchor"]}
        new: dict[str, Any] = {**old, "properties": {**old["properties"], "mode": {}}}
        self.assertEqual(classify(old, new), "compatible_extension_candidate")
        narrowed: dict[str, Any] = {**old, "properties": {**old["properties"], "title": {"type": "string"}}}
        self.assertEqual(classify(old, narrowed), "behavior_change")
        self.assertEqual(classify(old, {**new, "required": ["anchor", "mode"]}), "breaking_change")
        self.assertEqual(classify(old, {**old, "properties": {}}), "breaking_change")
        self.assertEqual(classify(old, {**old, "$schema": "urn:fixture-v2"}), "unknown_version")
        self.assertEqual(classify(old, {**old, "description": "An editorial change."}), "documentation_only")
        self.assertEqual(classify({"policy": [1]}, {"policy": [2]}), "behavior_change")

    def test_every_artifact_has_an_outcome_and_dirty_files_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args: str) -> str:
                return subprocess.check_output(
                    ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-C", tmp, *args], text=True,
                ).strip()

            git("init", "-q")
            for name in ("unchanged", "changed", "missing", "unreadable"):
                (repo / name).write_text(name, encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "before")
            baseline = git("rev-parse", "HEAD")
            paths = [p for p in repo.iterdir() if p.is_file()]
            lock = {
                "product": {"repo": "example/product", "commit": baseline}, "licence": {"disposition": "unreviewed"},
                "capabilities": [{"artifacts": ["changed"], "consumers": [294]}], "related": [],
                "artifacts": {p.name: {"blob": git("rev-parse", f"HEAD:{p.name}"), "role": "module"} for p in paths},
            }
            (repo / "changed").write_text("another shape", encoding="utf-8")
            (repo / "missing").unlink()
            (repo / "unreadable").write_text("different bytes", encoding="utf-8")
            new = repo / "tools/intel/contracts/unmapped.v1.json"
            new.parent.mkdir(parents=True)
            new.write_text("{}", encoding="utf-8")
            git("add", "-A")
            git("commit", "-qm", "after")
            latest = git("rev-parse", "HEAD")
            corrupt = git("rev-parse", "HEAD:unreadable")
            os.unlink(repo / ".git" / "objects" / corrupt[:2] / corrupt[2:])
            clean = audit(repo, lock, [latest], baseline)
            (repo / "unchanged").write_text("dirty", encoding="utf-8")
            self.assertEqual(clean, audit(repo, lock, [latest], baseline))
            with self.assertRaises(ValueError):
                audit(repo, lock, ["HEAD"], baseline)
            (snapshot,) = clean["snapshots"]
            self.assertEqual(snapshot["counts"], {"changed": 1, "missing": 1, "unchanged": 1, "unreadable": 1})
            self.assertEqual(snapshot["artifacts"]["changed"]["consumer_issues"], [294])
            self.assertIn("tools/intel/contracts/unmapped.v1.json", snapshot["unmapped_contracts"])
            self.assertNotIn("another shape", repr(clean))
