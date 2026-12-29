from dataclasses import asdict, replace
from json import dumps

from dsi_intelligence.commercial.use_rights import (
    Artifact,
    Context,
    Field,
    Grant,
    Journal,
    RetentionRule,
    Withdrawal,
    assess,
    assess_retention,
    grant_digest,
    journal_digest,
)

NOW = 10_000
A = "1" * 64
B = "2" * 64
NOTICE = "3" * 64
C = Context("tenant-one", "synthetic-person", "member", "analyst", "client_delivery", "client-role", 7, NOW)
J = Journal(7, ())
C = replace(C, journal_digest=journal_digest(J))
G = Grant("licence-one", "origin-one", A, C.tenant, C.subject, C.actor, C.role, C.purpose, C.recipient, "consent-one", "wallet-link-one", 100, NOW + 100, True)
SOURCE = Field("source-one", ("origin-one", A), (), True)
DERIVED = Field("risk-conclusion", None, ("source-one",), False)


def decision(*, context=C, journal=J, grants=(G,), fields=(SOURCE, DERIVED), verified=True):
    grants = tuple(grants)
    permitted = frozenset(grant_digest(g) for g in grants) if verified else frozenset()
    return assess(replace(context, verified_grants=permitted), journal, grants, fields)


def test_seven_distinct_purposes_never_inherit_from_paid_plan():
    purposes = ("display", "storage", "personal_export", "client_delivery", "api_resale", "hosted_ai", "training")
    for purpose in purposes:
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


def test_restore_needs_current_withdrawals_for_every_kind_including_pending_export():
    for kind, subject in (
        ("source", G.source),
        ("grant", G.key),
        ("consent", G.consent),
        ("wallet", G.wallet_link),
        ("member", G.actor),
        ("account", G.subject),
    ):
        change = Withdrawal(8, C.tenant, kind, subject, NOW)
        latest = replace(C, checkpoint=8)
        assert decision(context=latest).reasons == ("withdrawal_checkpoint_unverified",)
        journal = Journal(8, (change,))
        current = replace(latest, journal_digest=journal_digest(journal))
        assert decision(context=current, journal=journal).status == "withheld"
        assert decision(context=current, journal=Journal(8, ())).status == "unverified"
        future = Journal(8, (replace(change, effective_ms=NOW + 1),))
        assert decision(context=replace(current, journal_digest=journal_digest(future)), journal=future).status == "supported"
    assert decision(context=replace(C, checkpoint=8), journal=Journal(8, (Withdrawal(9, C.tenant, "account", G.subject, NOW),))).status == "unverified"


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
        restored = replace(C, checkpoint=1000, journal_digest=journal_digest(journal))
        assert decision(context=restored, journal=journal, grants=reversed(grants), fields=fields).status == "withheld"


def test_retention_uses_notice_bases_and_whole_inventory():
    categories = ("wallet", "report", "logs", "export", "share", "billing", "backup")
    rules = tuple(RetentionRule(k, "approved-processor", NOTICE, 1000, "required-record" if k == "billing" else None) for k in categories)
    items = tuple(Artifact(C.tenant, C.subject, k, "approved-processor", NOTICE, 9500, "restricted" if k == "billing" else "erased") for k in categories)

    def check(rows, r=rules, now=NOW):
        return assess_retention(rows, r, tenant=C.tenant, subject=C.subject, notice=NOTICE, deleted=True, now_ms=now)

    assert check(items).status == "supported"
    assert check((*items[:-1], replace(items[-1], tenant="other"))).status == "unverified"
    assert check(items[:-1]).reasons == ("inventory_incomplete",)
    assert check(items, (*rules[:-2], replace(rules[-2], continued_basis=None), rules[-1])).status == "withheld"
    assert check((*items[:-1], replace(items[-1], state="visible"))).status == "withheld"
    assert check(items, now=10500).reasons == ("deletion_or_retention_required",)
