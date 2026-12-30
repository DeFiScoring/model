from dataclasses import replace
from random import Random

import pytest

from dsi_intelligence.commercial.order import (
    BillingDocument,
    Cancellation,
    Consent,
    MarketPolicy,
    Quote,
    RenewalCharge,
    RenewalNotice,
    assess_order,
    assess_renewal,
    policy_digest,
    quote_digest,
)

NOW = 1_800_000_000_000
DAY = 86_400_000
HOUSE = ("fixture-workspace", "fixture-account", "fixture-order")
POLICY = MarketPolicy(
    "market-policy",
    "fixture-counsel",
    "fixture-seller",
    "MKT-A",
    "consumer",
    ("personal",),
    "XTS",
    2,
    "terms.one",
    NOW - DAY,
    NOW + 80 * DAY,
    True,
    "exclusive",
    "fixture-tax-review",
    "support.route",
    "cancel.route",
    DAY,
)
QUOTE = Quote(
    *HOUSE,
    "a" * 40,
    POLICY.id,
    policy_digest(POLICY),
    POLICY.seller,
    POLICY.market,
    POLICY.audience,
    "personal",
    POLICY.currency,
    POLICY.minor_unit_exponent,
    POLICY.terms,
    NOW,
    NOW + DAY,
    125,
    25,
    NOW + DAY,
    "exclusive",
    9,
    109,
    "monthly",
    NOW + 30 * DAY,
    136,
)
CONSENT = Consent(*HOUSE, quote_digest(QUOTE), QUOTE.account, NOW + 100, True)
INVOICE = BillingDocument(*HOUSE, "original.invoice", "invoice", POLICY.seller, POLICY.currency, NOW + 200, 109, quote_digest(QUOTE))
NOTICE = RenewalNotice(*HOUSE, quote_digest(QUOTE), NOW + 25 * DAY, QUOTE.renewal_at_ms, QUOTE.first_renewal_minor, POLICY.currency, POLICY.terms)

CHARGE = RenewalCharge(*HOUSE, quote_digest(QUOTE), QUOTE.renewal_at_ms, NOTICE.amount_minor, QUOTE.currency)


def review(quote=QUOTE, consent=CONSENT, policy=POLICY, docs=(INVOICE,), now=NOW + 1_000, *, verified=None):
    if verified is None:
        verified = frozenset({policy_digest(policy)}) if policy is not None else frozenset()
    return assess_order(quote, consent, policy, docs, now_ms=now, verified_policy_digests=verified)


def accept(quote, policy):
    quote = replace(quote, policy_digest=policy_digest(policy))
    consent = Consent(quote.workspace, quote.account, quote.order, quote_digest(quote), quote.account, CONSENT.accepted_at_ms, True)
    return quote, consent


@pytest.mark.parametrize(
    ("tax_mode", "tax", "total", "currency", "exponent"),
    [
        ("exclusive", 9, 109, "XTS", 2),
        ("inclusive", 9, 100, "XTS", 2),
        ("exempt", 0, 100, "JPY", 0),
    ],
)
def test_exact_supported_forms(tax_mode, tax, total, currency, exponent):
    quote = replace(QUOTE, tax_mode=tax_mode, tax_minor=tax, final_minor=total, currency=currency, minor_unit_exponent=exponent)
    policy = replace(POLICY, tax_mode=tax_mode, currency=currency, minor_unit_exponent=exponent)
    quote, consent = accept(quote, policy)
    result = review(quote, consent, policy, (replace(INVOICE, currency=currency, amount_minor=total, quote_digest=consent.quote_digest),))
    assert (result.status, result.documented_minor, result.net_documented_minor) == ("matched", total, total)


def test_missing_tax_wrong_cent_and_discount_expiry_never_default():
    for quote, reason in (
        (replace(QUOTE, tax_minor=None), "unknown_tax_or_minor_units"),
        (replace(QUOTE, tax_minor=False), "unknown_tax_or_minor_units"),
        (replace(QUOTE, final_minor=110), "checkout_total_mismatch"),
        (replace(QUOTE, discount_expires_ms=CONSENT.accepted_at_ms), "discount_expired"),
        (replace(QUOTE, discount_expires_ms=True), "discount_expiry_unverified"),
    ):
        result = review(quote, replace(CONSENT, quote_digest=quote_digest(quote)))
        assert reason in result.reasons and result.status != "matched"
    missing_tax = replace(POLICY, tax_authority=None)
    assert review(*accept(QUOTE, missing_tax), missing_tax).reasons == ("tax_policy_unverified",)
    assert review(docs=(replace(INVOICE, amount_minor=108),)).reasons == ("invoice_total_mismatch",)
    assert review(docs=(replace(INVOICE, quote_digest="b" * 64),)).reasons == ("document_scope_mismatch", "invoice_unverified")
    assert review(docs=(replace(INVOICE, workspace="other"),)).reasons == ("document_scope_mismatch", "invoice_unverified")
    assert review(docs=(replace(INVOICE, order="unmatched"),)).reasons == ("document_scope_mismatch", "invoice_unverified")
    assert review(docs=()).reasons == ("invoice_unverified",)


def test_policy_exclusion_withdrawal_and_consumer_or_business_are_scoped():
    assert review(policy=None).status == "unverified"
    excluded = replace(POLICY, permitted=False, tax_mode=None, tax_authority=None)
    assert review(*accept(QUOTE, excluded), excluded).reasons == ("market_excluded",)
    assert review(policy=replace(POLICY, expires_at_ms=NOW + 999)).reasons == ("policy_expired_or_not_effective",)
    assert review(policy=replace(POLICY, terms="withdrawn")).reasons == ("policy_scope_mismatch",)
    biz = replace(QUOTE, audience="business", purpose="professional", market="MKT-B")
    assert review(biz, replace(CONSENT, quote_digest=quote_digest(biz))).status == "blocked"
    allowed = replace(POLICY, audience="business", purposes=("professional",), market="MKT-B")
    biz, consent = accept(biz, allowed)
    invoice = replace(INVOICE, quote_digest=consent.quote_digest)
    assert review(biz, consent, allowed, (invoice,)).status == "matched"
    assert review().status == "matched"


def test_notice_price_change_and_cancellation_boundary():
    def renewal(notice=NOTICE, consent=CONSENT, cancellation=None, policy=POLICY, charge=CHARGE):
        return assess_renewal(
            QUOTE, consent, policy, notice, cancellation, now_ms=QUOTE.renewal_at_ms, verified_policy_digests=frozenset({policy_digest(POLICY)}), charge=charge
        )

    assert renewal().status == "matched"
    assert renewal(charge=None).reasons == ("renewal_charge_unverified",)
    assert renewal(charge=replace(CHARGE, amount_minor=CHARGE.amount_minor - 1)).reasons == ("renewal_requires_new_consent",)
    assert renewal(replace(NOTICE, amount_minor=NOTICE.amount_minor + 1)).reasons == ("renewal_requires_new_consent",)
    assert renewal(replace(NOTICE, sent_at_ms=QUOTE.renewal_at_ms)).reasons == ("renewal_notice_unverified",)
    assert renewal(consent=replace(CONSENT, subscription_consent=False)).reasons == ("consent_unverified",)
    stopped = Cancellation(*HOUSE, QUOTE.account, QUOTE.renewal_at_ms)
    assert renewal(cancellation=stopped).reasons == ("canceled_before_renewal",)
    assert (
        assess_renewal(
            QUOTE,
            CONSENT,
            POLICY,
            NOTICE,
            replace(stopped, effective_at_ms=QUOTE.renewal_at_ms + 1),
            now_ms=QUOTE.renewal_at_ms + 1,
            verified_policy_digests=frozenset({policy_digest(POLICY)}),
            charge=CHARGE,
        ).status
        == "matched"
    )
    assert renewal(cancellation=replace(stopped, account="foreign")).reasons == ("cancellation_unverified",)


def test_partial_credit_and_duplicate_documents_are_stable():
    credit = BillingDocument(*HOUSE, "credit.one", "credit", POLICY.seller, POLICY.currency, NOW + 500, 35, quote_digest(QUOTE), INVOICE.id)
    docs = [credit, INVOICE] * 500
    Random(7).shuffle(docs)
    out = review(docs=docs)
    assert (out.status, out.documented_minor, out.credited_minor, out.net_documented_minor, out.duplicates) == ("matched", 109, 35, 74, 998)
    assert review(docs=[INVOICE, credit, replace(credit, amount_minor=36)]).reasons == ("conflicting_document",)
    assert review(docs=[INVOICE, replace(credit, amount_minor=110)]).reasons == ("credit_exceeds_invoice",)
    assert review(docs=[INVOICE, replace(credit, invoice="different")]).reasons == ("credit_unmatched",)


def test_invoice_and_matching_receipt_are_not_double_counted():
    receipt = replace(INVOICE, id="fixture-receipt", kind="receipt", issued_ms=INVOICE.issued_ms + 1, invoice=INVOICE.id)
    assert review(docs=(receipt, INVOICE)).documented_minor == INVOICE.amount_minor
    assert review(docs=(INVOICE, replace(receipt, invoice="different"))).reasons == ("receipt_unmatched",)
    standalone = replace(receipt, invoice=None)
    assert review(docs=(standalone,)).reasons == ("invoice_unverified",)
    policy = replace(POLICY, invoice_required=False)
    quote, consent = accept(QUOTE, policy)
    assert review(quote, consent, policy, (replace(standalone, quote_digest=consent.quote_digest),)).status == "matched"


def test_replay_one_thousand_orders_with_shuffled_credits_and_duplicates():
    counts = {"matched": 0, "missing": 0, "excluded": 0, "duplicates": 0}
    rng = Random(31)
    for index in range(1000):
        quote = replace(QUOTE, order=f"fixture-order.{index}")
        consent = replace(CONSENT, order=quote.order, quote_digest=quote_digest(quote))
        invoice = replace(INVOICE, order=quote.order, quote_digest=consent.quote_digest)
        credit = replace(invoice, id="credit", kind="credit", invoice=invoice.id, amount_minor=17, issued_ms=invoice.issued_ms + 10)
        documents = [invoice, credit, invoice] if index % 20 else [credit]
        rng.shuffle(documents)
        result = review(quote, consent, POLICY, documents)
        if result.status == "matched":
            counts["matched"] += 1
            counts["duplicates"] += result.duplicates
            assert result.net_documented_minor == 92
        else:
            assert result.reasons == ("invoice_unverified",)
            counts["missing"] += 1
        if index % 25 == 0:
            excluded = replace(POLICY, permitted=False)
            blocked = review(*accept(quote, excluded), excluded)
            assert blocked.reasons == ("market_excluded",)
            counts["excluded"] += 1
    assert counts == {"matched": 950, "missing": 50, "excluded": 40, "duplicates": 950}


def test_amended_policy_with_same_id_cannot_be_substituted():
    policy = replace(POLICY, contact="amended.route")
    assert review(policy=policy).reasons == ("policy_receipt_mismatch",)
    quote, consent = accept(QUOTE, policy)
    assert review(quote, consent, policy, verified=frozenset({policy_digest(POLICY)})).reasons == ("market_policy_unverified",)
    assert review(verified=frozenset()).reasons == ("market_policy_unverified",)


def test_duplicate_conflict_diagnostics_are_independent_of_document_order():
    amended = replace(INVOICE, amount_minor=110)
    assert review(docs=(INVOICE, amended, amended)) == review(docs=(amended, amended, INVOICE))


@pytest.mark.parametrize(
    ("audience", "purpose", "excluded", "want"),
    [
        ("consumer", "personal", (), "matched"),
        ("business", "advisor_internal", (), "matched"),
        ("business", "enterprise_team", (), "matched"),
        ("business", "advisor_client_reports", ("advisor_client_reports",), "blocked"),
    ],
)
def test_sale_acceptance_matrix(audience, purpose, excluded, want):
    policy = replace(POLICY, audience=audience, purposes=(purpose,), excluded_purposes=excluded)
    quote, consent = accept(replace(QUOTE, audience=audience, purpose=purpose), policy)
    invoice = replace(INVOICE, quote_digest=consent.quote_digest)
    assert review(quote, consent, policy, (invoice,)).status == want
