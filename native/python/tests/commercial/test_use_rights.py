from dataclasses import asdict, replace
from json import dumps

import pytest

from dsi_intelligence.commercial.use_rights import (
    Artifact,
    Context,
    Field,
    Grant,
    Journal,
    Projection,
    RetentionRule,
    Standing,
    Withdrawal,
    assess,
    assess_retention,
    grant_digest,
    journal_digest,
    projection_digest,
    retention_rule_digest,
)

NOW = 10_000
A = "1" * 64
B = "2" * 64
NOTICE = "3" * 64
C = Context("tenant-one", "synthetic-person", "member", "analyst", "client_delivery", "client-role", NOW)
J = Journal(7, ())
CONTENT = "4" * 64
G = Grant("licence-one", "origin-one", A, C.tenant, C.subject, C.actor, C.role, C.purpose, C.recipient, "consent-one", "wallet-link-one", 100, NOW + 100, True)
SOURCE = Field("source-one", ("origin-one", A), (), True)
DERIVED = Field("risk-conclusion", None, ("source-one",), False)


def verified_standing(context, journal, artifact, grants):
    return Standing(
        journal.checkpoint,
        journal_digest(journal),
        context.now_ms,
        NOW + 1000,
        projection_digest(context, artifact),
        frozenset(grant_digest(g) for g in grants),
    )


def decision(*, context=C, journal=J, grants=(G,), fields=(SOURCE, DERIVED), verified=True):
    grants = tuple(grants)
    artifact = Projection(CONTENT, tuple(fields))
    standing = verified_standing(context, journal, artifact, grants if verified else ())
    return assess(context, journal, grants, artifact, observed_content_digest=CONTENT, standing=standing)


@pytest.mark.parametrize(
    "purpose",
    (
        "display",
        "storage",
        "personal_export",
        "client_delivery",
        "api_resale",
        "hosted_ai",
        "training",
        "research",
        "inference",
        "commercial_inference",
        "publication",
    ),
)
def test_exact_purpose_never_inherits_a_paid_plan_or_another_grant(purpose):
    ctx = replace(C, purpose=purpose, recipient="client-role" if purpose == "client_delivery" else None)
    matching = replace(G, purpose=purpose, recipient=ctx.recipient)
    assert decision(context=ctx, grants=(matching,)).status == "supported"
    assert decision(context=ctx, grants=()).status == "unverified"
    assert decision(context=ctx, grants=(matching,), verified=False).status == "unverified"
    if purpose != C.purpose:
        assert decision(context=ctx).status == "unverified"


def test_scope_attribution_and_restricted_derivation_are_atomic():
    for ctx in (replace(C, tenant="other"), replace(C, recipient="other"), replace(C, role="viewer"), replace(C, now_ms=G.expires_ms)):
        assert decision(context=ctx).status != "supported"
    assert decision(fields=(replace(SOURCE, attributed=False), DERIVED)).reasons == ("source_attribution_missing",)
    restricted = Field("private-field", ("restricted-source", B), (), True)
    composite = replace(DERIVED, inputs=(SOURCE.key, restricted.key))
    result = decision(fields=(SOURCE, restricted, composite))
    assert result.status == "unverified"
    for marker in (C.subject, C.actor, SOURCE.key, restricted.key, B):
        assert marker not in dumps(asdict(result))


@pytest.mark.parametrize("kind", ("source", "grant", "consent", "wallet", "member", "account", "artifact"))
def test_restore_needs_current_independent_withdrawals_for_every_kind(kind):
    artifact = Projection(CONTENT, (SOURCE, DERIVED))
    target = {
        "source": G.source,
        "grant": G.key,
        "consent": G.consent,
        "wallet": G.wallet_link,
        "member": G.actor,
        "account": G.subject,
        "artifact": projection_digest(C, artifact),
    }[kind]
    change = Withdrawal(8, C.tenant, kind, target, NOW)
    current = Journal(8, (change,))
    standing = verified_standing(C, current, artifact, (G,))
    assert assess(C, J, (G,), artifact, observed_content_digest=CONTENT, standing=standing).reasons == ("withdrawal_checkpoint_unverified",)
    result = assess(C, current, (G,), artifact, observed_content_digest=CONTENT, standing=standing)
    assert result.status == "withheld"
    assert result.reasons == ("authority_withdrawn",)
    truncated = Journal(8, ())
    assert assess(C, truncated, (G,), artifact, observed_content_digest=CONTENT, standing=standing).status == "unverified"
    future = Journal(8, (replace(change, effective_ms=NOW + 1),))
    fresh = verified_standing(C, future, artifact, (G,))
    assert assess(C, future, (G,), artifact, observed_content_digest=CONTENT, standing=fresh).status == "supported"


def test_invalid_sequence_and_standing_equal_to_expiry_are_unverified():
    artifact = Projection(CONTENT, (SOURCE, DERIVED))
    bad = Journal(8, (Withdrawal(9, C.tenant, "account", G.subject, NOW),))
    assert assess(
        C,
        bad,
        (G,),
        artifact,
        observed_content_digest=CONTENT,
        standing=verified_standing(C, bad, artifact, (G,)),
    ).reasons == ("withdrawal_checkpoint_unverified",)
    standing = replace(verified_standing(C, J, artifact, (G,)), expires_ms=NOW)
    for outdated in (None, standing, replace(standing, checked_at_ms=NOW + 1), replace(standing, checked_at_ms=NOW - 1)):
        assert assess(C, J, (G,), artifact, observed_content_digest=CONTENT, standing=outdated).reasons == ("standing_not_current",)


def test_incomplete_or_cyclic_derivations_cannot_support_a_conclusion():
    for fields in ((DERIVED,), (replace(DERIVED, inputs=(DERIVED.key,)),), (SOURCE, SOURCE), (replace(SOURCE, source=None),)):
        assert decision(fields=fields).status == "unverified"
    assert decision(grants=(G, replace(G, expires_ms=NOW))).reasons == ("conflicting_grant",)


def test_one_thousand_grants_before_and_after_withdrawal_are_repeatable():
    grants = tuple(replace(G, key=f"grant.{n}", source=f"origin.{n}") for n in range(1000))
    fields = tuple(Field(f"field.{n}", (g.source, A), (), True) for n, g in enumerate(grants))
    revoked = tuple(Withdrawal(n + 1, C.tenant, "grant", g.key, NOW) for n, g in enumerate(grants))
    for _ in range(2):
        assert decision(grants=grants, fields=fields).status == "supported"
        journal = Journal(1000, revoked)
        assert decision(journal=journal, grants=reversed(grants), fields=fields).status == "withheld"


def test_retention_uses_notice_bases_and_whole_inventory():
    categories = ("wallet", "report", "logs", "export", "share", "billing", "backup")
    rules = tuple(RetentionRule(k, "approved-processor", NOTICE, 1000, "required-record" if k == "billing" else None) for k in categories)
    items = tuple(Artifact(C.tenant, C.subject, k, "approved-processor", NOTICE, 9500, "restricted" if k == "billing" else "erased") for k in categories)

    def check(rows, r=rules, now=NOW, verified=None):
        permitted = frozenset(retention_rule_digest(rule) for rule in r) if verified is None else verified
        return assess_retention(rows, r, tenant=C.tenant, subject=C.subject, notice=NOTICE, deleted=True, now_ms=now, verified_rules=permitted)

    assert check(items).status == "supported"
    assert check((*items[:-1], replace(items[-1], tenant="other"))).status == "unverified"
    assert check(items[:-1]).reasons == ("inventory_incomplete",)
    assert check(items, (*rules[:-2], replace(rules[-2], continued_basis=None), rules[-1])).status == "withheld"
    assert check((*items[:-1], replace(items[-1], state="visible"))).status == "withheld"
    assert check(items, now=10500).reasons == ("deletion_or_retention_required",)
    assert check(items, verified=frozenset()).reasons == ("retention_policy_unverified",)
    amended = (*rules[:-2], replace(rules[-2], continued_basis="claimed-legal-basis"), rules[-1])
    verified = frozenset(retention_rule_digest(rule) for rule in rules)
    assert check(items, r=amended, verified=verified).reasons == ("retention_policy_unverified",)
    damaged = (replace(items[0], notice="6" * 64), *items[1:-1], replace(items[-1], state="visible"))
    assert check(damaged) == check(tuple(reversed(damaged)))
    assert check(damaged).reasons == ("deletion_or_retention_required", "retention_policy_unverified")


def test_repeated_lineage_edge_cannot_support_a_projection():
    assert decision(fields=(SOURCE, replace(DERIVED, inputs=(SOURCE.key, SOURCE.key)))).reasons == ("lineage_unverified",)


def test_research_access_does_not_authorize_local_hosted_commercial_training_or_publication():
    research = replace(G, purpose="research", recipient=None)
    for purpose in ("inference", "hosted_ai", "commercial_inference", "training", "publication", "api_resale", "personal_export"):
        ctx = replace(C, purpose=purpose, recipient=None)
        assert decision(context=ctx, grants=(research,)).reasons == ("source_grant_unverified",)
    assert decision(context=replace(C, purpose="research", recipient=None), grants=(research,)).status == "supported"


def test_cache_receipt_binds_content_and_lineage_to_the_current_artifact_and_recipient():
    artifact = Projection(CONTENT, (SOURCE, DERIVED))
    standing = verified_standing(C, J, artifact, (G,))

    def use(item, content=CONTENT, context=C, current=standing):
        return assess(context, J, (G,), item, observed_content_digest=content, standing=current)

    assert use(artifact).status == "supported"
    assert use(artifact, content=B).reasons == ("artifact_content_mismatch",)
    assert use(replace(artifact, fields=(SOURCE,))).reasons == ("projection_not_current",)
    for ctx in (replace(C, recipient="foreign-client"), replace(C, role="viewer")):
        assert use(artifact, context=ctx).reasons == ("projection_not_current",)
    at_expiry = replace(C, now_ms=G.expires_ms)
    assert use(artifact, context=at_expiry).reasons == ("standing_not_current",)
    refreshed = verified_standing(at_expiry, J, artifact, (G,))
    assert use(artifact, context=at_expiry, current=refreshed).reasons == ("grant_not_current",)

    correction = Projection(B, artifact.fields, replaces=projection_digest(C, artifact))
    assert use(correction, content=B).reasons == ("projection_not_current",)
    revised = verified_standing(C, J, correction, (G,))
    assert use(correction, content=B, current=revised).status == "supported"
    assert use(artifact, current=revised).reasons == ("projection_not_current",)
    assert use(replace(correction, replaces=A), content=B, current=revised).reasons == ("projection_not_current",)


def test_pending_pre_exit_export_and_corrected_copy_both_require_a_fresh_rights_check():
    before_exit = Projection(CONTENT, (SOURCE, DERIVED))
    prepared = verified_standing(C, J, before_exit, (G,))
    assert assess(C, J, (G,), before_exit, observed_content_digest=CONTENT, standing=prepared).status == "supported"

    delivery = replace(C, now_ms=NOW + 1)
    journal = Journal(8, (Withdrawal(8, C.tenant, "account", G.subject, NOW + 1),))
    assert assess(delivery, J, (G,), before_exit, observed_content_digest=CONTENT, standing=prepared).reasons == ("standing_not_current",)
    last = verified_standing(delivery, journal, before_exit, (G,))
    assert assess(delivery, J, (G,), before_exit, observed_content_digest=CONTENT, standing=last).status == "unverified"
    assert assess(delivery, journal, (G,), before_exit, observed_content_digest=CONTENT, standing=last).status == "withheld"

    corrected = Projection(B, before_exit.fields, replaces=projection_digest(C, before_exit))
    updated = verified_standing(delivery, journal, corrected, (G,))
    result = assess(delivery, journal, (G,), corrected, observed_content_digest=B, standing=updated)
    assert result.status == "withheld"
    assert dumps(asdict(result), sort_keys=True) == '{"reasons": ["authority_withdrawn"], "status": "withheld"}'


def test_personal_export_cannot_be_used_as_a_client_delivery_scope():
    ctx = replace(C, purpose="personal_export", recipient=C.subject)
    grant = replace(G, purpose="personal_export", recipient=C.subject)
    assert decision(context=ctx, grants=(grant,)).status == "supported"
    other = replace(ctx, recipient=C.recipient)
    assert decision(context=other, grants=(replace(grant, recipient=other.recipient),)).reasons == ("purpose_scope_unverified",)


def test_allowing_a_coarse_right_does_not_cover_a_new_source_version():
    newer = replace(SOURCE, source=(G.source, B))
    assert decision(fields=(newer, DERIVED)).reasons == ("source_grant_unverified",)
    assert decision(fields=(newer, DERIVED), grants=(replace(G, version=B),)).status == "supported"
