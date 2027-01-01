import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from cli.audit_compatibility import audit, classify, decode_contract


class AuditTest(unittest.TestCase):
    def test_contract_json_preserves_numbers_and_rejects_ambiguous_values(self) -> None:
        before = decode_contract(b'{"limit":0.100000000000000001}')
        after = decode_contract(b'{"limit":0.100000000000000002}')
        self.assertEqual(classify(before, after), "behavior_change")
        for raw in (b'{"n":NaN}', b'{"n":Infinity}', b'{"nested":{"n":1,"n":2}}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                decode_contract(raw)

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
        self.assertEqual(classify({"policy": [True]}, {"policy": [1]}), "behavior_change")
        self.assertEqual(classify({"policy": []}, {"policy": [], "version": 2}), "unknown_version")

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
            contract = repo / "tools/intel/contracts/known.v1.json"
            contract.parent.mkdir(parents=True)
            contract.write_text('{"policy":true}', encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "before")
            baseline = git("rev-parse", "HEAD")
            paths = [p for p in repo.iterdir() if p.is_file()]
            lock: dict[str, Any] = {
                "product": {"repo": "example/product", "commit": baseline}, "licence": {"disposition": "unreviewed"},
                "capabilities": [{"artifacts": ["changed"], "consumers": [294]}], "related": [],
                "artifacts": {p.name: {"blob": git("rev-parse", f"HEAD:{p.name}"), "role": "module"} for p in paths},
            }
            contract_path = contract.relative_to(repo).as_posix()
            lock["artifacts"][contract_path] = {"blob": git("rev-parse", f"HEAD:{contract_path}"), "role": "contract"}
            (repo / "changed").write_text("another shape", encoding="utf-8")
            (repo / "missing").unlink()
            (repo / "unreadable").write_text("different bytes", encoding="utf-8")
            contract.write_text('{"policy":false,"policy":true}', encoding="utf-8")
            new = repo / "tools/intel/contracts/unmapped.v1.json"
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
            self.assertEqual(snapshot["counts"], {"changed": 1, "missing": 1, "unchanged": 1, "unreadable": 2})
            self.assertEqual(snapshot["artifacts"]["changed"]["consumer_issues"], [294])
            self.assertEqual(snapshot["artifacts"]["missing"]["compatibility"], "obsolete")
            self.assertEqual(snapshot["artifacts"]["unchanged"]["compatibility"], "compatible")
            self.assertEqual(snapshot["artifacts"][contract_path]["compatibility"], "unreviewed")
            self.assertIn("tools/intel/contracts/unmapped.v1.json", snapshot["unmapped_contracts"])
            self.assertNotIn("another shape", repr(clean))
