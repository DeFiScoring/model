from dataclasses import replace
from json import loads
from pathlib import Path
from random import Random

import pytest

from dsi_intelligence.commercial.offer import (
    SURFACES,
    Catalog,
    Limit,
    Observation,
    Override,
    Scope,
    Terms,
    Usage,
    compare,
    quota,
)

NOW = 1_800_000_000_000
REV = "a" * 40


def scope(plan="pro"):
    return Scope(plan, "fixture-workspace", "fixture-member", "member", "personal", "personal", "personal_local_pdf")


BASE = Terms("available", True, "personal", "preserve_existing", Limit("capped", "reports", "rolling_day", 3))


@pytest.mark.parametrize("plan,cap", (("free", 0), ("pro", 3), ("plus", 7), ("enterprise", 10)))
def test_four_synthetic_plans_at_every_limit_boundary(plan, cap):
    subject = scope(plan)
    rules = Catalog(REV, {(subject.plan, subject.feature): Limit("capped", "reports", "rolling_day", cap)})
    for count in sorted({0, max(0, cap - 1), cap, cap + 1}):
        read = Usage(subject, REV, "reports", "rolling_day", 0, NOW, NOW + 100)
        result = quota(subject, rules, read, count, revision=REV, now_ms=NOW)
        assert result.status == ("allow" if count <= cap else "deny")


def test_unknown_stale_wrong_unit_and_scope_cannot_increase_rights():
    s = scope()
    read = Usage(s, REV, "reports", "rolling_day", 1, NOW, NOW + 100)
    rules = Catalog(REV, {(s.plan, s.feature): BASE.limit})
    for bad in (
        replace(read, unit="bytes"),
        replace(read, window="cardinality"),
        replace(read, used=-1),
        replace(read, used=True),
        replace(read, window_end_ms=NOW),
        replace(read, scope=replace(s, workspace="other")),
        replace(read, scope=replace(s, role="viewer")),
    ):
        assert quota(s, rules, bad, 1, revision=REV, now_ms=NOW).status == "unverified"
    assert quota(s, Catalog(REV, {}), read, 1, revision=REV, now_ms=NOW).reason == "unknown_limit"
    assert quota(replace(s, feature="typo"), rules, read, 1, revision=REV, now_ms=NOW).status == "unverified"
    assert quota(s, rules, read, -1, revision=REV, now_ms=NOW).reason == "invalid_quantity"


def test_limit_modes_and_time_bound_override():
    s = scope("enterprise")
    read = Usage(s, REV, "reports", "rolling_day", 1, NOW, NOW + 100)

    def ask(kind, override=None, cap=None):
        return quota(
            s,
            Catalog(REV, {(s.plan, s.feature): Limit(kind, "reports", "rolling_day", cap)}),
            read,
            10,
            revision=REV,
            now_ms=NOW,
            override=override,
            authorized_issuers=frozenset({"fixture-terms"}),
        )

    assert ask("disabled").status == "deny"
    assert ask("unbounded").status == "allow"
    assert ask("metered").reason == "separate_metered_authority_required"
    assert ask("absent").reason == "unknown_limit"
    assert ask("negotiated").reason == "contract_override_required"
    approved = Override(s, REV, NOW - 1, NOW + 1, Limit("capped", "reports", "rolling_day", 11), "fixture-terms")
    assert ask("negotiated", approved).status == "allow"
    assert ask("negotiated", replace(approved, expires_at_ms=NOW)).reason == "override_unverified"
    assert ask("capped", approved, cap=3).reason == "override_unverified"
    assert ask("unbounded", cap=10).reason == "invalid_limit"
    assert ask("negotiated", replace(approved, scope=replace(s, workspace="foreign"))).status == "unverified"


def seen(s, terms=BASE):
    return [Observation(n, s, REV, NOW - 1, NOW + 1, terms) for n in SURFACES]


def test_personal_issued_and_release_rights_are_separate():
    s = scope()
    rows = seen(s)
    assert compare(s, BASE, rows, revision=REV, now_ms=NOW).status == "match"
    pro = replace(s, audience="advisor", purpose="client_delivery", feature="issued_pdf")
    assert compare(pro, BASE, seen(pro), revision=REV, now_ms=NOW).status == "mismatch"
    assert compare(pro, replace(BASE, use_right="client_delivery"), rows, revision=REV, now_ms=NOW).status == "unverified"
    assert compare(s, BASE, rows[:-1], revision=REV, now_ms=NOW).status == "unverified"
    off = replace(rows[-1], terms=replace(BASE, rollout_enabled=False))
    result = compare(s, BASE, [*rows[:-1], off], revision=REV, now_ms=NOW)
    assert result.reasons == ("release:rollout_enabled_mismatch",)
    assert result.remedies == ("verify_release_or_withdraw_claim",)
    assert compare(s, replace(BASE, availability="beta"), seen(s, replace(BASE, availability="beta")), revision=REV, now_ms=NOW).status == "unverified"


def test_enterprise_boundaries_revocation_and_shuffle_are_stable():
    s = scope("enterprise")
    rows = seen(s)
    promise = replace(rows[0], terms=replace(BASE, limit=Limit("unbounded", "reports", "rolling_day", None)))
    stale = replace(rows[-1], expires_at_ms=NOW)
    observed = [promise, *rows[1:-1], stale]
    expected = compare(s, BASE, observed, revision=REV, now_ms=NOW)
    repeated = observed * 200
    Random(7).shuffle(repeated)
    assert compare(s, BASE, repeated, revision=REV, now_ms=NOW) == expected
    assert expected.reasons == ("promise:limit_mismatch", "release:missing_or_stale")
    assert compare(s, BASE, [*rows, promise], revision=REV, now_ms=NOW).reasons == ("promise:conflicting_observations",)


def test_nonboolean_rollout_and_unbound_membership_cannot_match():
    s = scope()
    rows = seen(s)
    impostor = replace(rows[-1], terms=replace(BASE, rollout_enabled=1))
    assert compare(s, BASE, [*rows[:-1], impostor], revision=REV, now_ms=NOW).reasons == ("release:missing_or_stale",)
    assert compare(replace(s, member=""), BASE, rows, revision=REV, now_ms=NOW).status == "unverified"
    for release in (replace(rows[-1], scope=replace(s, role="viewer")), replace(rows[-1], version=True)):
        assert compare(s, BASE, [*rows[:-1], release], revision=REV, now_ms=NOW).reasons == ("release:missing_or_stale",)


def test_pinned_unknown_key_observation_is_unverified_in_assurance():
    artifact = loads(Path(__file__).with_name("offer_website_observed.json").read_text())
    assert artifact["website_revision"] == "cd2ae32530765360e5ebe5626f2a2e4c8bad7a59"
    assert artifact["observed"] == {"decision_allows": True, "display_maximum": 0}
    subject = replace(scope("pro"), feature="qa.unregistered")
    revision = artifact["website_revision"]
    read = Usage(subject, revision, "reports", "rolling_day", 0, NOW, NOW + 100)
    assert quota(subject, Catalog(revision, {}), read, 1, revision=revision, now_ms=NOW).reason == "unknown_limit"


@pytest.mark.parametrize(
    ("plan", "audience", "purpose", "feature", "right", "want"),
    [
        ("pro", "personal", "personal", "personal_local_pdf", "personal", "match"),
        ("plus", "advisor", "client_delivery", "client_pdf", "personal", "mismatch"),
        ("plus", "advisor", "client_delivery", "client_pdf", "professional", "mismatch"),
        ("enterprise", "enterprise", "client_delivery", "client_pdf", "professional", "mismatch"),
        ("enterprise", "enterprise", "professional", "team_pdf", "professional", "match"),
        ("enterprise", "enterprise", "client_delivery", "client_pdf", "client_delivery", "match"),
    ],
)
def test_audience_and_client_use_acceptance_matrix(plan, audience, purpose, feature, right, want):
    subject = replace(scope(plan), audience=audience, purpose=purpose, feature=feature)
    terms = replace(BASE, use_right=right)
    assert compare(subject, terms, seen(subject, terms), revision=REV, now_ms=NOW).status == want


def test_disabled_and_stale_catalog_never_support_an_available_offer():
    subject = scope()
    disabled = replace(BASE, limit=Limit("disabled", "reports", "rolling_day", None))
    result = compare(subject, disabled, seen(subject, disabled), revision=REV, now_ms=NOW)
    assert result.status == "mismatch"
    assert result.reasons == ("offer:available_with_disabled_limit",)
    read = Usage(subject, REV, "reports", "rolling_day", 0, NOW, NOW + 100)
    stale = Catalog("b" * 40, {(subject.plan, subject.feature): BASE.limit})
    assert quota(subject, stale, read, 1, revision=REV, now_ms=NOW).reason == "catalog_revision_mismatch"
