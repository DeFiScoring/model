"""Attribution and explicit objections are independent of answer survival."""

import json

from assistant.test_routed import CLAIMS, answers, f, timed_out, verdicts  # noqa: F401


def test_a_partly_successful_review_records_the_objection(f):  # noqa: F811
    report, calls = f.go({"one": answers(), "two": verdicts("allow", "deny")})
    assert calls == {"one": 1, "two": 1}
    assert report["route"]["review"] == "partial_objection"
    assert [c["text"] for c in report["answer"]["claims"]] == [CLAIMS[0]["text"]]
    assert CLAIMS[1]["text"] not in json.dumps(report)


def test_two_completed_model_attempts_are_attributed_after_full_withdrawal(f):  # noqa: F811
    report, calls = f.go({"one": answers(), "two": verdicts("deny", "deny")})
    assert calls == {"one": 1, "two": 1} and report["answer"]["claims"] == []
    assert report["qualification"] == "unqualified_development_run"
