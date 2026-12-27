"""Known answers of the legacy reference. They stay after it is gone."""

from __future__ import annotations

from pathlib import Path

from inference.inference_support import Answers
from legacy import needs_legacy
from routing.routing_support import choose

from dsi_intelligence.routing.compare import compare_arms, sign_test
from dsi_intelligence.routing.hosted import consent_subject, payload_problems

ANSWERS = Answers(Path(__file__).with_name("fixtures") / "known-answers.v1.json")


def test_known_answers() -> None:
    ANSWERS.check({
        "consentSubject": lambda r: consent_subject(**r), "payloadProblems": payload_problems, "compareArms": lambda rows, arms, o: compare_arms(rows, arms, **o),
        "signTest": sign_test,
    })
    assert choose([])["policy_digest"] == ANSWERS.data["policy_digest"]


@needs_legacy
def test_the_known_answers_are_those_of_the_legacy() -> None:
    ANSWERS.check_legacy()
