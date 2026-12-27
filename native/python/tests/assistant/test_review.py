"""Who can settle a claim, and who cannot."""

from __future__ import annotations

import json
from typing import Any

import pytest
from assistant.assistant_support import NOW, PRODUCT, Json, code_of, ctx, replies, run
from conftest import Repo

from dsi_intelligence.assistant.ask import ask
from dsi_intelligence.assistant.evidence import create_git_evidence
from dsi_intelligence.assistant.review import apply_reviews, review_packet
from dsi_intelligence.core.contracts import problems

NAMES = {
    "person.reader": "reader", "person.reader.work": "reader", "person.writer": "model-operator", "model.local": "model-operator", "model.challenger": "m2",
    "model.third": "m3",
}
PERSON = {"id": "person.reader", "role": "independent-code-reviewer", "kind": "human"}
MODEL = {"id": "model.challenger", "role": "independent-code-reviewer", "kind": "model"}
CLAIMS = [
    {"text": "An entry lasts for 300 seconds.", "quote": "expire after 300 seconds", "evidence": ["E1"]},
    {"text": "Null stands for a miss.", "quote": "A miss returns null.", "evidence": ["E1"]},
]


class Reviewed:
    def __init__(self, repo: Repo, claims: list[Json] | None = None) -> None:
        revision = repo.commit({"docs/a.md": "Entries expire after 300 seconds.\nA miss returns null.\n"})
        self.query = {"question": "How do entries expire?", "repo": PRODUCT, "revision": revision, "release": "none"}
        source = create_git_evidence(clone=repo.dir, repo=PRODUCT, scope=["docs/"], now=NOW)
        self.a = run(ask(self.query, source=source, infer=replies(claims or CLAIMS), ctx=ctx()))
        self.packet = review_packet(self.a)

    def decide(self, n: int, outcome: str, who: Json, **over: Any) -> Json:
        return {
            "schema": "dsi.decision.v1", "id": f"decision.{n}.{who['id']}.{outcome}", "kind": "review",
            "subject": {"kind": "evidence", "digest": self.packet["items"][n]["subject"]}, "outcome": outcome, "reason": "read_the_lines", "decided_by": who,
            "policy_digest": None, "evidence_ids": [], "decided_at": NOW, "expires_at": "2026-07-01T00:00:00.000Z", **over,
        }

    def apply(self, *decisions: Json, signed: bool = True, **over: Any) -> Json:
        """Each decision comes with the subject of the claim that was reviewed, as a caller hands it over."""

        def handed(d: Json) -> Json:
            return d if "envelope" in d else {"subject": (d.get("subject") or {}).get("digest", self.packet["items"][0]["subject"]), "envelope": d}

        o = {"authenticate": (lambda d, _: d) if signed else None, "identity_of": NAMES.get, **over}
        return apply_reviews(self.a, [handed(d) for d in decisions] if signed else decisions, at=NOW, query=self.query, ctx=ctx(), **o)


@pytest.fixture
def f(repo: Repo) -> Reviewed:
    return Reviewed(repo)


def supports(a: Json) -> list[str]:
    return [c["support"] for c in a["claims"]]


def refusals(a: Json) -> list[str]:
    return [x["reason"] for x in a["refused_reviews"]]


def test_a_reviewer_gets_the_claim_and_its_lines_and_no_opinion_of_anyone_else(f: Reviewed) -> None:
    assert [i["claim"] for i in f.packet["items"]] == [c["text"] for c in f.a["claims"]]
    assert all(len(i["citations"]) == 1 and "model.local" not in json.dumps(i) for i in f.packet["items"])


def test_a_person_settles_a_claim_and_the_receipt_passes_only_when_every_claim_is_settled(f: Reviewed) -> None:
    one = f.apply(f.decide(0, "allow", PERSON))
    assert (supports(one), one["receipt"]["result"]) == (["reviewed", "needs_review"], "incomplete")
    both = f.apply(f.decide(0, "allow", PERSON), f.decide(1, "allow", PERSON))
    assert (both["claims_to_review"], both["receipt"]["result"], problems("receipt", both["receipt"])) == (0, "passed", [])


def test_a_literal_claim_that_waits_for_a_reader_is_in_the_packet_and_a_person_can_settle_it(repo: Repo) -> None:
    f = Reviewed(repo, [{"text": "Entries expire after 300 seconds.", "quote": "Entries expire after 300 seconds.", "evidence": ["E1"]}])
    assert f.packet["items"][0]["look_for"] == ["literal_not_read"]
    assert f.apply(f.decide(0, "allow", PERSON))["receipt"]["result"] == "passed"
    assert f.apply(f.decide(0, "allow", MODEL))["receipt"]["result"] == "incomplete"


def test_agreement_of_a_second_model_proves_nothing_and_its_objection_counts(f: Reviewed) -> None:
    yes = f.apply(f.decide(0, "allow", MODEL), f.decide(1, "allow", {**MODEL, "id": "model.third"}))
    assert [(c["support"], c["review"]["accepted_by_models"]) for c in yes["claims"]] == [("needs_review", 1)] * 2
    assert yes["receipt"]["result"] == "incomplete"
    no = f.apply(f.decide(0, "allow", PERSON), f.decide(0, "deny", MODEL))
    assert (len(no["claims"]), no["rejected_claims"][-1]["reason"]) == (1, "reviewer_objected")
    every = f.apply(f.decide(0, "deny", MODEL), f.decide(1, "deny", MODEL))
    assert (every["status"], every["answered_by"], every["receipt"]["result"]) == ("abstained", None, "failed")


def test_an_unsigned_late_foreign_or_self_made_review_settles_nothing(f: Reviewed) -> None:
    assert supports(f.apply(f.decide(0, "allow", PERSON), signed=False))[0] == "needs_review"
    a = f.apply(
        f.decide(0, "allow", {**PERSON, "id": "model.local"}), f.decide(0, "allow", PERSON, subject={"kind": "evidence", "digest": "0" * 64}),
        f.decide(0, "allow", PERSON, decided_at="2026-04-01T00:00:00.000Z", expires_at="2026-05-01T00:00:00.000Z"), {"nonsense": True},
        f.decide(0, "allow", PERSON, kind="gate"))
    assert refusals(a) == ["reviewer_is_author", "other_subject", "outside_its_time", "decision_not_valid", "not_a_review"]
    assert supports(a)[0] == "needs_review"

    def forged(*_: Any) -> Json:
        raise ValueError("bad signature")

    b = f.apply(f.decide(0, "allow", PERSON), authenticate=forged)
    assert (refusals(b), supports(b)[0]) == (["decision_not_valid"], "needs_review")
    for nonsense in (None, 1, "x", [], {"subject": [], "envelope": {}}):
        assert refusals(apply_reviews(f.a, [nonsense], authenticate=forged, identity_of=NAMES.get, at=NOW, query=f.query, ctx=ctx())) == ["other_subject"]


def test_names_of_one_person_count_once_and_an_author_cannot_review_under_a_second_name(f: Reviewed) -> None:
    def named(id: str) -> Json:
        return {**PERSON, "id": id}

    twice = f.apply(f.decide(0, "allow", PERSON), f.decide(0, "allow", named("person.reader.work")))
    assert (supports(twice)[0], twice["claims"][0]["review"]["accepted_by_people"]) == ("reviewed", 1)
    # The objection counts, whichever name it came under.
    objected = f.apply(f.decide(0, "deny", named("person.reader.work")), f.decide(0, "allow", PERSON))
    assert objected["rejected_claims"][-1]["reason"] == "reviewer_objected"
    bad = f.apply(f.decide(0, "allow", named("person.writer")), f.decide(0, "allow", named("person.nobody")))
    assert (refusals(bad), supports(bad)[0]) == (["reviewer_is_author", "reviewer_unknown"], "needs_review")
    assert refusals(f.apply(f.decide(0, "allow", PERSON), author_ids=["model.unlisted"])) == ["author_unknown"]
    assert code_of(lambda: f.apply(identity_of=None)) == "identities_required"


def test_the_signature_is_checked_for_the_claim_that_was_reviewed_and_a_decision_cannot_be_moved(f: Reviewed) -> None:
    seen: list[tuple[str, str]] = []
    first, second = (i["subject"] for i in f.packet["items"])

    def note(d: Json, c: Json) -> Json:
        seen.append((c["purpose"], c["subject"]))
        return d

    f.apply(f.decide(1, "allow", PERSON), authenticate=note)
    assert seen == [("claim-review", second)]
    moved = f.apply({"subject": first, "envelope": f.decide(1, "allow", PERSON)}, {"subject": "0" * 64, "envelope": f.decide(0, "allow", PERSON)})
    assert (refusals(moved), supports(moved)) == (["other_subject", "other_subject"], ["needs_review", "needs_review"])
