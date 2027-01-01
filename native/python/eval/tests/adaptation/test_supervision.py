"""Public aggregate studies and the current-memory port, with no case or result text."""

import json
import unittest

from dsi_eval.adaptation.supervision import propose
from dsi_eval.core.canonical import digest, seal

from .test_decision import CONTROL, CORPUS, frozen_option

FREEZE = "2026-04-30T00:00:00Z"


def report(day, *, evidence="synthetic_rehearsal", corpus=CORPUS, split="development", failures=6):
    seen = f"2026-04-{day:02d}T00:00:00Z"
    arm, run = digest("baseline arm"), digest(["baseline", day])
    return seal(
        {
            "schema": "dsi.portfolio-study/1",
            "task_kind": "triage",
            "qualified": False,
            "baseline": {"arm": arm, "candidate": CONTROL, "run": run},
            "assessed_at": seen,
            "cohort": {"split": split},
            "arms": [
                {
                    "arm": arm,
                    "candidate": CONTROL,
                    "run": run,
                    "evidence": evidence,
                    "parts": {"corpus": corpus},
                    "window": {"measured_from": seen, "measured_at": seen},
                    "gates": [
                        {"metric": "supported_answer", "measured": {"unobserved": 0, "families": 8, "families_passed": 8 - failures, "cases": 10, "cases_not_passed": failures}}
                    ],
                }
            ],
        }
    )


def advice(**over):
    return {
        "schema": "dsi.memory-access.v1",
        "repo": "example/model",
        "as_of": FREEZE,
        "status": "ok",
        "revocation_sequence": 7,
        "advice": [
            {
                "id": "invented-memory",
                "decision_digest": digest("invented review"),
                "receipt_digests": [digest("invented receipt")],
                "body": {"cause": "invented private lesson text"},
            }
        ],
        **over,
    }


def current(*, plan_id, memory_ids, as_of):
    assert as_of == FREEZE and memory_ids == ["invented-memory"]
    return {"plan_id": plan_id, "status": "current", "reasons": []}


class Supervision(unittest.TestCase):
    def make(self, reports, **over):
        option = over.pop("option", "retrieval")
        comparison = frozen_option(option, digest(option))
        return propose(comparison, reports, over.pop("memory", advice()), now=FREEZE, **{"check_memory": current, **over})

    def test_recurring_development_failures_and_current_memory_only_propose_one_change(self):
        found = self.make([report(1), report(2)])
        self.assertEqual((found["status"], found["option"], found["gap"]["families"], found["gap"]["periods"]), ("rehearsal", "retrieval", 6, 2))
        self.assertEqual((found["review_required"], found["training_authorized"], found["qualified"]), (True, False, False))
        self.assertNotIn("invented private lesson", json.dumps(found))
        self.assertNotIn("invented-memory", json.dumps(found))
        self.assertEqual(found["comparison"], frozen_option("retrieval", digest("retrieval"))["digest"])
        self.assertIn("no_recurring_gap", self.make([report(1), report(2)], option="adapter")["problems"])
        self.assertEqual(self.make([report(1), report(2), report(3)], option="adapter")["status"], "rehearsal")

    def test_wrong_corpus_holdout_overlap_and_incomplete_failures_cannot_drive_a_proposal(self):
        earlier = report(1)
        for later, reason in (
            (report(2, corpus=digest("another corpus")), "control_or_development_cohort_changed"),
            (report(2, split="heldout"), "control_or_development_cohort_changed"),
            (report(1), "development_run_repeated"),
            (report(2, failures=4), "no_recurring_gap"),
        ):
            with self.subTest(reason=reason):
                self.assertIn(reason, self.make([earlier, later])["problems"])

    def test_report_and_memory_standing_are_rechecked_before_use(self):
        observed = [report(day, evidence="reported_observation") for day in (1, 2)]
        self.assertIn("development_evidence_unverified", self.make(observed)["problems"])

        def verify(r):
            return r in observed

        self.assertEqual(self.make(observed, verify_study=verify)["status"], "proposed_for_review")
        self.assertIn("memory_review_not_current", self.make(observed, verify_study=verify, check_memory=None)["problems"])

        def check_stale(**asked):
            return {"plan_id": asked["plan_id"], "status": "stale", "reasons": [{"status": "withdrawn"}]}

        self.assertIn("memory_review_not_current", self.make(observed, verify_study=verify, check_memory=check_stale)["problems"])
        self.assertIn("memory_advice_unavailable", self.make(observed, verify_study=verify, memory=advice(as_of="2026-04-29T00:00:00Z"))["problems"])
