"""Qualification, withdrawal, rollback and restart on copied files. The verifier is a stand-in with a secret of the test."""

import hashlib
import hmac
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dsi_eval.adaptation.decision import decide, freeze_comparison, measurement
from dsi_eval.adaptation.example import SCOPE, TASK, statement
from dsi_eval.adaptation.promotion import package, rehearse
from dsi_eval.adaptation.state import State, Trust, profile_of
from dsi_eval.core.canonical import canonical, digest, seal
from dsi_eval.core.errors import DsiError
from tests.learning.test_learning import result

from .test_decision import CONTROL, CORPUS, EARLY, measured

NOW, SOON, END, AFTER = "2026-06-10T00:00:00Z", "2026-06-11T00:00:00Z", "2026-08-01T00:00:00Z", "2026-08-02T00:00:00Z"
REGISTRY_PROFILE = digest("invented registry profile")


class Signer:
    """A person with a key. The signature stands beside the decision, as it does with the real authority."""

    def __init__(self):
        self.known, self.revoked = {}, set()

    def sign(self, subject, name, **over):
        d = {
            "schema": "dsi.decision.v1", "id": f"decision.{name}", "kind": "human-approval", "subject": {"kind": "evidence", "digest": digest(subject)}, "outcome": "allow",
            "reason": "reviewed", "decided_by": {"id": "owner", "role": "human-owner", "kind": "human"}, "policy_digest": None, "evidence_ids": [],
            "decided_at": NOW, "expires_at": END, **over,
        }  # fmt: skip
        self.known[digest(d)] = self._mac(d)
        return d

    @staticmethod
    def _mac(d):
        return hmac.new(b"test key", canonical(d).encode(), hashlib.sha256).hexdigest()

    def verify(self, d):
        return self.known.get(digest(d)) == self._mac(d) and d["id"] not in self.revoked


class Rollback(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.root, self.signer = Path(made.name), Signer()
        self.trust = Trust(("builder", "evaluator"), self.signer.verify, lambda n: n)
        (self.root / "registry").mkdir()
        self.path = self.root / "registry" / "state.json"
        self.state = State.create(self.path)
        self.old, self.new = self.profile("old"), self.profile("new")

    def profile(self, name):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        if not (folder / "adapter.bin").exists():
            (folder / "adapter.bin").write_text(f"bytes of {name}")
        sources = [digest(f"data of {name}")] + ([CORPUS] if name == "new" else [])
        return profile_of(folder, name=name, sources=sources)

    def qualify(self, profile, name, *, now=NOW, decision=None, trust=None, **over):
        s = statement(profile, **over)
        return self.state.qualify(s, profile, decision or self.signer.sign(s, name), trust=trust or self.trust, now=now)

    def ask(self, profile, *, now=NOW, scope=SCOPE, tokens=1024, state=None, task=TASK):
        a = (state or State.load(self.path)).answer(profile, task_kind=task, scope=scope, context_tokens=tokens, trust=self.trust, now=now)
        self.assertIs(a["simulated"], True)
        return a["reason"] or ("active" if a["active"] else "qualified")

    def both(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        self.assertIsNone(self.qualify(self.new, "2"))

    def back(self, name="3", **over):
        request = self.state.rollback_request(TASK, digest(self.old))
        return self.state.roll_back(request, over.pop("decision", None) or self.signer.sign(request, name), trust=over.pop("trust", self.trust), now=over.pop("now", NOW))

    def test_an_empty_registry_qualifies_nothing(self):
        self.assertEqual([self.ask(p) for p in (self.old, None, {}, "latest")], ["not_qualified_for_task"] * 4)

    def test_only_exactly_the_signed_use_is_qualified(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        self.assertEqual(self.ask(self.old), "active")
        self.assertEqual(self.ask(self.old, task="other_task"), "not_qualified_for_task")
        self.assertEqual(self.ask(self.old, scope={**SCOPE, "max_classification": "public"}), "active")
        for scope in ({**SCOPE, "max_classification": "restricted"}, {**SCOPE, "risk_ceiling": "medium"}, {**SCOPE, "risk_ceiling": "none"}, {}):
            self.assertEqual(self.ask(self.old, scope=scope), "outside_scope")
        self.assertEqual((self.ask(self.old, tokens=4096), self.ask(self.old, tokens=True)), ("active", "context_over_qualification"))
        self.assertEqual(self.ask(self.old, tokens=4097), "context_over_qualification")
        self.assertEqual(self.ask(self.old, now=END), "qualification_expired")

    def test_a_changed_file_is_another_candidate(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        (self.root / "old" / "adapter.bin").write_text("bytes of 0ld")
        self.assertEqual(self.ask(self.profile("old")), "not_qualified_for_task")
        s = statement(self.new)
        self.assertEqual(self.state.qualify(s, self.profile("old"), self.signer.sign(s, "x"), trust=self.trust, now=NOW), "profile_changed")

    def test_decisions_that_do_not_count(self):
        s = statement(self.old)

        def by(**who):
            return self.signer.sign(s, "x", decided_by={"id": "owner", "role": "human-owner", "kind": "human", **who})

        forged = {**self.signer.sign(s, "y"), "reason": "altered"}
        cases = [
            (by(id="builder"), "decider_not_independent"),
            (by(role="independent-code-reviewer"), "decision_not_by_owner"),
            (by(kind="model"), "decision_invalid_decision"),
            (self.signer.sign(statement(self.new), "x"), "decision_subject_changed"),
            (self.signer.sign(s, "x", outcome="deny"), "decision_not_allowed"),
            (self.signer.sign(s, "x", decided_at="2026-06-01T00:00:00Z", expires_at="2026-06-02T00:00:00Z"), "decision_decision_expired"),
            (forged, "decision_unverified"),
        ]
        for d, why in cases:
            self.assertEqual(self.qualify(self.old, "", decision=d), why)
        for trust, why in (
            (Trust((), self.signer.verify, lambda n: n), "authors_unknown"),
            (Trust(("builder",), None, lambda n: n), "decision_unverified"),
            (Trust(("builder",), self.signer.verify, None), "identities_unchecked"),
            (Trust(("builder",), self.signer.verify, lambda n: "one"), "decider_not_independent"),
        ):
            self.assertEqual(self.qualify(self.old, "z", trust=trust), why)
        self.assertEqual((State.load(self.path).events, self.ask(self.old)), ([], "not_qualified_for_task"))

    def test_a_signature_works_once(self):
        d = self.signer.sign(statement(self.old), "1")
        self.assertIsNone(self.qualify(self.old, "", decision=d))
        self.assertEqual(self.qualify(self.old, "", decision=d), "version_not_newer")
        newer = statement(self.old, version=2)
        self.assertEqual(self.qualify(self.old, "1", version=2, decision=self.signer.sign(newer, "1")), "decision_replayed")
        self.assertIsNone(self.qualify(self.new, "2"))
        request = self.state.rollback_request(TASK, digest(self.old))
        signed = self.signer.sign(request, "3")
        self.assertIsNone(self.state.roll_back(request, signed, trust=self.trust, now=NOW))
        self.assertIsNone(self.qualify(self.new, "4", version=2))
        self.assertEqual(self.state.roll_back(request, signed, trust=self.trust, now=NOW), "decision_replayed")
        again = self.signer.sign(request, "5")  # the same words signed again are still about the earlier state
        self.assertEqual(self.state.roll_back(request, again, trust=self.trust, now=NOW), "rollback_for_other_state")
        self.assertEqual(self.ask(self.new), "active")

    def test_rollback_and_restart(self):
        self.both()
        self.assertEqual((self.ask(self.old), self.ask(self.new)), ("qualified", "active"))
        self.assertIsNone(self.back())
        self.assertEqual((self.ask(self.old), self.ask(self.new)), ("active", "qualified"))

    def test_rollback_only_reaches_a_version_that_is_still_valid(self):
        self.assertIsNone(self.qualify(self.old, "1", expires_at=SOON))
        self.assertIsNone(self.qualify(self.new, "2"))
        self.assertEqual(self.back(now=SOON), "qualification_expired")
        self.signer.revoked.add("decision.1")
        self.assertEqual(self.back("4"), "decision_unverified")
        self.signer.revoked.clear()
        self.state.withdraw(digest("data of old"), reason="right ended", now=NOW)
        self.assertEqual(self.back("5"), "withdrawn")
        request = self.state.rollback_request(TASK, digest("never seen"))
        self.assertEqual(self.state.roll_back(request, self.signer.sign(request, "6"), trust=self.trust, now=NOW), "rollback_target_never_qualified")
        self.assertEqual(self.ask(self.new), "active")

    def test_withdrawn_evaluation_blocks_rollback_and_stays_withdrawn_after_restart(self):
        receipt = digest("withdrawn evaluation")
        self.assertIsNone(self.qualify(self.old, "1", evidence=[receipt]))
        self.assertIsNone(self.qualify(self.new, "2", evidence=[digest("separate evaluation")]))
        self.state.withdraw(receipt, reason="evaluation invalidated", now=NOW)
        self.state = State.load(self.path, at_least=len(self.state.events), known_head=self.state.head)
        self.assertEqual(self.back(), "withdrawn")
        self.assertEqual(self.ask(self.old), "withdrawn")
        self.assertEqual(self.ask(self.new), "active")

    def test_a_rollback_needs_a_signature_too(self):
        self.both()
        request = self.state.rollback_request(TASK, digest(self.old))
        unsigned = {**self.signer.sign(request, "3"), "id": "decision.other"}
        cases = [
            (unsigned, "decision_unverified"),
            (self.signer.sign(request, "3", outcome="deny"), "decision_not_allowed"),
            (self.signer.sign(request, "3", decided_by={"id": "builder", "role": "human-owner", "kind": "human"}), "decider_not_independent"),
            (self.signer.sign(statement(self.old), "3"), "decision_subject_changed"),
            (None, "decision_invalid_decision"),
        ]
        for d, why in cases:
            self.assertEqual(self.state.roll_back(request, d, trust=self.trust, now=NOW), why)
        self.assertEqual(self.state.roll_back({**request, "force": True}, self.signer.sign(request, "3"), trust=self.trust, now=NOW), "rollback_for_other_state")
        self.assertEqual((self.ask(self.new), len(State.load(self.path).events)), ("active", 2))

    def test_kinds_of_task_do_not_touch_each_other(self):
        self.both()
        self.assertIsNone(self.qualify(self.old, "7", task_kind="other_task"))
        self.state.withdraw(digest("something else"), reason="unrelated", now=NOW)
        self.assertEqual((self.ask(self.new), self.ask(self.old, task="other_task"), self.ask(self.old)), ("active", "active", "qualified"))

    def test_statements_that_nobody_can_sign(self):
        cases = [
            ({"schema": "x"}, "statement_fields"),
            ({"note": "x"}, "statement_fields"),
            ({"version": 0}, "statement_values"),
            ({"profile": "latest"}, "statement_values"),
            ({"task_kind": ""}, "statement_values"),
            ({"task_kind": "with-a-dash"}, "statement_values"),
            ({"task_kind": "newline\n"}, "statement_values"),
            ({"task_kind": "a" * 61}, "statement_values"),
            ({"evidence": [f"{i:064x}" for i in range(65)]}, "statement_without_evidence"),
            ({"measured": None}, "statement_figures"),
            ({"measured": {"latency_ms_p95": -1, "cost_per_accepted_micros": None}}, "statement_figures"),
            ({"measured": {"latency_ms_p95": "1", "cost_per_accepted_micros": None}}, "statement_figures"),
            ({"measured": {"latency_ms_p95": None, "cost_per_accepted_micros": 0.5}}, "statement_figures"),
            ({"scope": {}}, "statement_values"),
            ({"max_context_tokens": 0}, "statement_values"),
            ({"evidence": []}, "statement_without_evidence"),
            ({"evidence": "a" * 64}, "statement_without_evidence"),
            ({"evidence": ["x"]}, "statement_without_evidence"),
            ({"evidence": ["a" * 64] * 2}, "statement_without_evidence"),
            ({"issued_at": END}, "statement_dates"),
            ({"issued_at": "soon"}, "statement_dates"),
            ({"expires_at": "never"}, "statement_dates"),
            ({"expires_at": NOW}, "statement_not_valid_now"),
            ({"issued_at": SOON}, "statement_not_valid_now"),
        ]
        for over, why in cases:
            s = {**statement(self.old), **over}
            self.assertEqual(self.state.qualify(s, self.old, self.signer.sign(s, "x"), trust=self.trust, now=NOW), why, over)
        self.assertIsNone(self.qualify(self.old, "1", issued_at=NOW))

    def test_steps_and_files_that_are_refused(self):
        for what, reason, now in (("x", "r", NOW), ("a" * 64, "", NOW), ("a" * 64, "r", "now")):
            with self.assertRaises(TypeError):
                self.state.withdraw(what, reason=reason, now=now)
        (self.root / "empty").mkdir()
        with self.assertRaisesRegex(DsiError, "profile_files"):
            profile_of(self.root / "empty", name="x", sources=[])
        (self.root / "old" / "link").symlink_to(self.root / "new" / "adapter.bin")
        with self.assertRaisesRegex(DsiError, "profile_files"):
            self.profile("old")
        with self.assertRaisesRegex(DsiError, "file_exists"):
            State.create(self.path)
        self.assertEqual(self.qualify(self.new, "x", trust=Trust(("builder", ""), self.signer.verify, lambda n: n)), "authors_unknown")

    def test_a_withdrawn_source_ends_the_candidate_and_stays_ended(self):
        self.both()
        self.state.withdraw(digest("data of new"), reason="consent withdrawn", now=NOW)
        self.assertEqual((self.ask(self.new), self.ask(self.old)), ("withdrawn", "qualified"))
        self.assertFalse(self.state.answer(self.new, task_kind=TASK, scope=SCOPE, context_tokens=1, trust=self.trust, now=NOW)["active"])
        self.assertEqual(self.qualify(self.new, "9", version=2), "withdrawn")
        self.assertIsNone(self.back())
        self.assertEqual((self.ask(self.new), self.ask(self.old)), ("withdrawn", "active"))

    def test_a_decision_that_the_authority_takes_back_ends_at_once(self):
        self.both()
        self.signer.revoked.add("decision.2")
        self.assertEqual(self.ask(self.new), "decision_unverified")

    def test_expired_decision_cannot_qualify_or_restore_an_artifact_after_restart(self):
        old = statement(self.old)
        self.assertIsNone(self.qualify(self.old, "1", decision=self.signer.sign(old, "1", expires_at=SOON)))
        self.assertIsNone(self.qualify(self.new, "2"))
        self.state = State.load(self.path)
        self.assertEqual(self.ask(self.old, now=SOON), "decision_decision_expired")
        self.assertEqual(self.back(now=SOON), "decision_decision_expired")
        self.assertEqual(self.ask(self.new, now=SOON), "active")

    def test_revoked_rollback_does_not_leave_the_target_active_after_restart(self):
        self.both()
        self.assertIsNone(self.back())
        self.signer.revoked.add("decision.3")
        self.assertEqual(self.ask(self.old), "rollback_decision_unverified")
        self.assertEqual(self.ask(self.new), "qualified")

    def test_rehearsal_preserves_real_reviewer_alias_checks_for_the_rollback_target(self):
        self.assertIsNone(self.qualify(self.old, "1"))

        def aliases(name):
            return "same person" if name in ("owner", "builder") else name

        changed = Trust(self.trust.authors, self.signer.verify, aliases)
        rehearsal = self.rehearse(self.new, trust=changed)
        self.assertIsNone(rehearsal["steps"]["put_in_place"])
        self.assertEqual(rehearsal["steps"]["rolled_back"], "decider_not_independent")
        self.assertFalse(rehearsal["passed"])

    def test_an_interrupted_write_does_not_change_live_or_restarted_state(self):
        self.both()
        before = self.path.read_bytes()
        with patch.object(Path, "replace", side_effect=OSError("invented interrupted write")), self.assertRaises(OSError):
            self.state.withdraw(digest("data of new"), reason="consent withdrawn", now=NOW)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.ask(self.new, state=self.state), "active")
        self.assertEqual(self.ask(self.new), "active")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_a_same_length_rewritten_history_is_refused_by_its_witness(self):
        self.both()
        self.state.withdraw(digest("data of new"), reason="consent withdrawn", now=NOW)
        seen = len(self.state.events)
        anchor = self.state.head
        restored = json.loads(self.path.read_text())
        restored["events"][-1] = seal({**restored["events"][-1], "what": digest("some unrelated data")})
        self.path.write_text(json.dumps(restored))
        with self.assertRaisesRegex(DsiError, "state_changed"):
            State.load(self.path, at_least=seen, known_head=anchor)

    def test_a_changed_or_older_file_is_refused(self):
        self.both()
        full = self.path.read_text()
        self.state.withdraw(digest("data of new"), reason="consent withdrawn", now=NOW)
        seen = len(self.state.events)
        self.path.write_text(full)  # the copy from before the withdrawal
        with self.assertRaisesRegex(DsiError, "state_is_older"):
            State.load(self.path, at_least=seen)
        value = json.loads(full)
        for change in (lambda v: v["events"].pop(0), lambda v: v["events"][0].update(active="e" * 64), lambda v: v["events"].reverse(), lambda v: v.update(schema="x")):
            v = json.loads(full)
            change(v)
            self.path.write_text(json.dumps(v))
            with self.assertRaises(DsiError):
                State.load(self.path)
        for change in ({"seq": 5}, {"previous": "e" * 64}):  # sealed again, and still no part of the chain
            self.path.write_text(json.dumps({**value, "events": [value["events"][0], seal({**value["events"][1], **change})]}))
            with self.assertRaisesRegex(DsiError, "state_changed"):
                State.load(self.path)

    def rehearse(self, profile, **over):
        return rehearse(self.path.parent, "state.json", statement(profile), profile, **{"task_kind": TASK, "scope": SCOPE, "trust": self.trust, "now": NOW, **over})

    def test_the_rehearsal_works_on_a_copy(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        before = self.path.read_bytes()
        r = self.rehearse(self.new)
        self.assertEqual((r["passed"], r["rolls_back_to"], r["approvals"]), (True, digest(self.old), "stand-in"))
        self.assertIsNone(r["steps"]["withdrawal_after_restart"])
        self.assertEqual((self.path.read_bytes(), self.ask(self.new)), (before, "not_qualified_for_task"))

    def test_rehearsal_refuses_paths_outside_the_copy(self):
        before = self.path.read_bytes()
        for name in (str(self.path), "../state.json"):
            with self.assertRaisesRegex(TypeError, "^rehearsal_state_name$"):
                rehearse(self.path.parent, name, statement(self.new), self.new, task_kind=TASK, scope=SCOPE, trust=self.trust, now=NOW)
        (self.path.parent / "other.json").symlink_to(self.path)
        with self.assertRaisesRegex(TypeError, "^rehearsal_links$"):
            self.rehearse(self.new)
        self.assertEqual(self.path.read_bytes(), before)

    def test_the_rehearsal_fails_when_there_is_no_way_back(self):
        self.assertEqual(self.rehearse(self.new)["steps"]["rolled_back"], "no_earlier_version")
        self.assertIsNone(self.qualify(self.old, "1", expires_at=SOON))
        self.assertEqual(self.rehearse(self.new, now=SOON)["steps"]["rolled_back"], "qualification_expired")
        self.signer.revoked.add("decision.1")
        r = self.rehearse(self.new)
        self.assertEqual((r["passed"], r["steps"]["rolled_back"]), (False, "decision_unverified"))

    def for_corpus(self, corpus):
        if corpus in self.new["sources"]:
            return self.new
        return {**self.new, "sources": [*self.new["sources"], corpus]}

    def documents(self, receipt=None, comparison=None):
        arm, candidate, plan = (digest(s) for s in ("selected arm", "selected candidate", "experiment plan"))
        parts = {"corpus": CORPUS, "prompt": digest("prompt fixture")}
        r = seal(
            {
                "schema": "dsi.portfolio-receipt/2",
                "linkage": "bound_references",
                "arm": arm,
                "candidate": candidate,
                "profile": REGISTRY_PROFILE,
                "task_kind": TASK,
                "parts": parts,
                "synthetic": False,
                "identity": "verified",
                "result": "completed",
                "verdict": "go",
                "against": [],
                "open": [],
                "gates": [{"status": "pass"}],
                "contamination": "no_overlap_found",
                "expires_at": END,
                "measured_at": EARLY,
                "cohort": {"split": "heldout"},
                "budget": {"context_tokens": 4096},
                "comparisons": [
                    {
                        "arm": arm,
                        "against": digest("control arm"),
                        "against_candidate": CONTROL,
                        "against_run": digest("control run"),
                        "difference": 0.12,
                        "ci95": [0.06, 0.18],
                        "sign_test_p_holm": 0.01,
                    }
                ],
                "evidence": {"plan": plan, "judged_at": NOW, **{k: digest(k) for k in ("run", "outcomes", "scan", "corpus_partition", "criteria", "identity_proof")}},
                **(receipt or {}),
            }
        )
        frozen = freeze_comparison(
            {
                "control": CONTROL,
                "candidate": candidate,
                "profile": REGISTRY_PROFILE,
                "task_kind": TASK,
                "scope": SCOPE,
                "context_tokens": 4096,
                "corpus": CORPUS,
                "configuration": digest(parts),
                "plan": plan,
                "rehearsal_profile": digest(self.for_corpus((comparison or {}).get("corpus", CORPUS))),
                "rollback_profile": digest(self.old),
                "option": "prompt-constraint",
                "frozen_at": "2026-04-30T00:00:00Z",
                "window": {"from": EARLY, "through": NOW},
                **(comparison or {}),
            }
        )
        selected = measurement(
            result(frozen["option"], 0.12, [0.06, 0.18]),
            control=frozen["control"],
            corpus=frozen["corpus"],
            measured_at=EARLY,
            valid_until=END,
            comparison=frozen,
            evidence=digest(r),
        )
        decision = decide([selected], control=frozen["control"], corpus=frozen["corpus"], now=NOW)
        return r, frozen, selected, decision

    def binding(self, receipt):
        return {"candidate": receipt["candidate"], "parts": dict(receipt["parts"]), "mapping": digest("registry map"), "model_kind": "chat", "specialist": None}

    def package(self, receipt=None, comparison=None, **over):
        r, frozen, selected, go = self.documents(receipt, comparison)
        profile = self.for_corpus(frozen["corpus"])
        s = {
            **statement(profile, evidence=[digest(r)], issued_at=NOW),
            "schema": "dsi.model-qualification.v2",
            "profile": REGISTRY_PROFILE,
            "binding": self.binding(r),
            **over.pop("statement", {}),
        }
        rehearsed = rehearse(self.path.parent, "state.json", s, profile, task_kind=TASK, scope=SCOPE, trust=self.trust, now=NOW, comparison=frozen)
        stored_rehearsal = seal({**rehearsed, **over.pop("rehearsal_change", {})})

        def verified(facts):
            # Test-only proof pinned to the original documents.
            return facts == {"receipts": [r], "measurements": [selected], "decision": go}

        def registry_request(facts):
            if facts != {"statement": s, "receipts": [r], "authors": ["builder"], "as_of": NOW}:
                return {}
            return {"operation": "model_qualify", "audience": "models", "subject": {"kind": "evidence", "digest": digest(s)}, "input_digest": digest(s), "authors": ["builder"]}

        given = {
            "receipts": [r],
            "measurements": [selected],
            "verify_evidence": verified,
            "decision": go,
            "rehearsal": stored_rehearsal,
            "verify_rehearsal": lambda found: found == rehearsed,
            "verify_registry": registry_request,
            "authors": ["builder"],
            "rollback_owner": "operator",
            "allowed_scope": SCOPE,
            "now": NOW,
        }
        return package(s, **{**given, **over})

    def test_a_complete_package_is_still_unsigned(self):
        """The receipt is invented and claims to be real. That claim is what the evaluator and the person have to check."""
        self.assertIsNone(self.qualify(self.old, "1"))
        p = self.package()
        self.assertEqual((p["problems"], p["status"], p["signed"], p["qualified"]), ([], "ready_for_signature", False, False))
        self.assertEqual(p["statement"]["profile"], REGISTRY_PROFILE)
        self.assertEqual(self.ask(self.new), "not_qualified_for_task")

    def test_historical_statement_cannot_be_submitted_for_signature(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        packet = self.package(statement={"schema": "dsi.model-qualification.v1"})
        self.assertIn("registry_binding_required", packet["problems"])

    def test_registry_rechecks_the_exact_statement_and_its_receipts(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        for verify in (None, lambda _: False):
            with self.subTest(verify=verify):
                packet = self.package(verify_registry=verify)
                self.assertIn("registry_validation_required", packet["problems"])
        for field in ("weights", "tokenizer", "template", "adapter", "quantization", "runtime", "profile"):
            with self.subTest(field=field):
                receipt, _, _, _ = self.documents()
                binding = self.binding(receipt)
                binding["parts"][field] = digest("substituted " + field)
                packet = self.package(statement={"binding": binding})
                self.assertIn("statement_for_other_comparison", packet["problems"])

    def test_registry_request_must_name_the_exact_statement_and_its_authors(self):
        self.assertIsNone(self.qualify(self.old, "1"))

        def check(**replacement):
            def request(review):
                subject = digest(review["statement"])
                return {
                    "operation": "model_qualify",
                    "audience": "models",
                    "subject": {"kind": "evidence", "digest": subject},
                    "input_digest": subject,
                    "authors": review["authors"],
                    **replacement,
                }

            return self.package(verify_registry=request)

        self.assertEqual(check()["status"], "ready_for_signature")
        for changed in ({"input_digest": digest("another statement")}, {"authors": ["other"]}, {"operation": "model_admit"}):
            self.assertIn("registry_validation_required", check(**changed)["problems"])

    def test_a_decision_from_another_corpus_cannot_authorize_the_same_packet(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        other = digest("another invented corpus")
        different = decide(
            [measured(result("prompt-constraint", 0.12, [0.06, 0.18]), corpus=other)],
            control=CONTROL,
            corpus=other,
            now=NOW,
        )
        self.assertEqual(different["next"], "prompt-constraint")
        packet = self.package(decision=different)
        self.assertEqual((packet["status"], packet["signed"], packet["qualified"]), ("blocked", False, False))
        parts = {"corpus": other, "prompt": digest("prompt fixture")}
        replaced = {"corpus": other, "configuration": digest(parts)}
        foreign_receipt, _, foreign_selected, foreign_decision = self.documents({"parts": parts}, replaced)
        self.assertEqual(self.package({"parts": parts}, replaced)["status"], "ready_for_signature")
        for material in ({"decision": foreign_decision}, {"measurements": [foreign_selected]}, {"receipts": [foreign_receipt]}):
            with self.subTest(field=tuple(material)):
                self.assertEqual(self.package(**material)["status"], "blocked")

    def test_rehearsal_proof_and_a_rollback_target_with_withdrawn_ancestry(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        self.assertIn("rollback_unverified", self.package(verify_rehearsal=None)["problems"])
        self.assertIn("rollback_unverified", self.package(rehearsal_change={"final_head": digest("other witnessed state")})["problems"])

        old = {**self.old, "sources": [CORPUS]}
        self.assertIsNone(self.qualify(old, "2"))
        r, frozen, _, _ = self.documents(comparison={"rollback_profile": digest(old)})
        s = {**statement(self.new, evidence=[digest(r)], issued_at=NOW), "profile": REGISTRY_PROFILE}
        replay = rehearse(self.path.parent, "state.json", s, self.new, task_kind=TASK, scope=SCOPE, trust=self.trust, now=NOW, comparison=frozen)
        self.assertEqual(replay["withdrawn"], CORPUS)
        self.assertEqual(replay["steps"]["rolled_back"], "withdrawn")
        self.assertFalse(replay["passed"])
        self.assertEqual(self.ask(old), "active")

    def test_a_resealed_rehearsal_without_steps_cannot_prepare_a_signature(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        packet = self.package(rehearsal_change={"steps": {}})
        self.assertEqual(packet["status"], "blocked")

    def test_the_selected_control_pair_has_to_show_the_claimed_gain(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        r, _, _, _ = self.documents()
        [pair] = r["comparisons"]
        troubled = {"comparisons": [{**pair, "difference": -0.02, "ci95": [-0.06, 0.02], "sign_test_p_holm": 0.3}]}
        packet = self.package(troubled)
        self.assertEqual(packet["status"], "blocked")

    def test_historical_and_unverified_inputs_remain_blocked(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        old = decide([measured(result("prompt-constraint", 0.12, [0.06, 0.18]))], control=CONTROL, corpus=CORPUS, now=NOW)
        self.assertIn("comparison_unresolved", self.package(decision=old)["problems"])
        self.assertIn("receipt_lineage_unresolved", self.package({"schema": "dsi.portfolio-receipt/1"})["problems"])
        for verifier in (None, lambda _: False):
            self.assertIn("evaluation_unverified", self.package(verify_evidence=verifier)["problems"])

    def test_the_selected_identity_and_evidence_join_are_checked(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        for fields, reason in (
            ({"candidate": digest("other candidate")}, "receipt_of_other_candidate"),
            ({"control": digest("other control")}, "receipt_for_other_control"),
            ({"configuration": digest("other features")}, "receipt_for_other_configuration"),
            ({"task_kind": "unrelated_task"}, "receipt_for_other_task"),
            ({"plan": digest("other comparison plan")}, "receipt_for_other_plan"),
        ):
            with self.subTest(field=tuple(fields)):
                self.assertIn(reason, self.package(comparison=fields)["problems"])
        self.assertIn("receipt_measurement_changed", self.package({"measured_at": NOW})["problems"])
        self.assertIn("receipt_outside_evaluation_window", self.package({"measured_at": SOON})["problems"])
        self.assertIn("rehearsal_of_other_experiment", self.package(rehearsal_change={"comparison": digest("another comparison")})["problems"])
        self.assertIn("rehearsal_outside_review_window", self.package(rehearsal_change={"rehearsed_at": EARLY})["problems"])
        _, _, selected, go = self.documents()
        stored = json.loads(json.dumps({"measurements": [selected], "decision": go}))
        self.assertEqual(self.package(**stored)["status"], "ready_for_signature")
        wrong_option = seal({**go, "next": "retrieval"})
        self.assertIn("decision_of_other_experiment", self.package(decision=wrong_option)["problems"])

    def test_what_blocks_a_package(self):
        self.assertIsNone(self.qualify(self.old, "1"))
        cases = [
            ({"receipt": {"profile": digest(self.old)}}, "receipt_of_other_profile"),
            ({"receipt": {"synthetic": True}}, "receipt_is_synthetic"),
            ({"receipt": {"identity": "unverified"}}, "receipt_without_identity"),
            ({"receipt": {"result": "unrun"}}, "receipt_not_completed"),
            ({"receipt": {"verdict": "defer"}}, "evaluator_said_defer"),
            ({"receipt": {"against": ["events:invented_numbers:1"]}}, "regression_or_failed_gate"),
            ({"receipt": {"gates": [{"status": "fail"}]}}, "gate_not_passed"),
            ({"receipt": {"contamination": "not_scanned"}}, "contamination_not_excluded"),
            ({"receipt": {"expires_at": NOW}}, "receipt_expired"),
            ({"receipt": {"expires_at": SOON}}, "statement_outlives_its_evidence"),
            ({"receipts": []}, "evidence_incomplete"),
            ({"receipt": {"schema": "x"}}, "receipt_not_sealed"),
            ({"receipt": {"gates": []}}, "gate_not_passed"),
            ({"receipt": {"gates": None}}, "gate_not_passed"),
            ({"receipt": {"expires_at": None}}, "receipt_expired"),
            ({"now": END}, "statement_expired"),
            ({"now": "now"}, "statement_expired"),
            ({"rehearsal": None}, "rollback_not_rehearsed"),
            ({"rehearsal": self.rehearse(self.old)}, "rollback_not_rehearsed"),
            ({"rehearsal_change": {"passed": False}}, "rollback_not_rehearsed"),
            ({"receipts": [{"schema": "dsi.portfolio-receipt/1", "verdict": "go"}]}, "receipt_not_sealed"),
            ({"rehearsal": seal({**self.rehearse(self.new), "statement": "a" * 64})}, "rollback_not_rehearsed"),
            ({"decision": seal({"next": "retrieval", "input_digest": "a" * 64})}, "no_go_decision"),
            ({"authors": []}, "responsible_people_unknown"),
            ({"authors": ["builder", ""]}, "responsible_people_unknown"),
            ({"decision": None}, "no_go_decision"),
            ({"decision": decide([], control=CONTROL, corpus=CORPUS, now=NOW)}, "no_go_decision"),
            ({"rollback_owner": None}, "responsible_people_unknown"),
            ({"allowed_scope": {**SCOPE, "max_classification": "public"}}, "scope_wider_than_evaluated"),
            ({"statement": {"version": 0}}, "statement_values"),
        ]
        for over, why in cases:
            p = self.package(**over)
            self.assertEqual((p["status"], p["qualified"]), ("blocked", False), why)
            self.assertIn(why, p["problems"])

    def test_the_commands(self):
        def call(*args):
            done = subprocess.run([sys.executable, "-m", "dsi_eval.adaptation", *args], capture_output=True, text=True, check=False)
            return done.returncode, json.loads(done.stdout) if done.stdout else None

        code, shown = call("rehearse")
        self.assertEqual((code, shown["rehearsal"]["passed"], shown["old_signed"], shown["rolled_back"]), (0, True, None, None))
        self.assertEqual([shown[k]["reason"] for k in ("empty", "old_in_place", "old_after_its_end")], ["not_qualified_for_task", None, "qualification_expired"])
        self.assertEqual((shown["after_withdrawal"]["new"]["reason"], shown["after_withdrawal"]["old"]["status"]), ("withdrawn", "qualified"))
        self.assertEqual(call("table")[0], 0)
        self.assertEqual({r["status"] for r in call("drafts")[1]}, {"blocked"})
        for bad in ((), ("train",), ("table", "x")):
            self.assertEqual(call(*bad)[0], 2)


if __name__ == "__main__":
    unittest.main()
