"""Offline reconciliation of accepted offers, market policy, invoice evidence and renewal consent."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Literal

from ..core.canonical import digest
from ..core.kit import is_int

REVISION = re.compile(r"[a-f0-9]{40}")
CURRENCY = re.compile(r"[A-Z]{3}")
TaxMode = Literal["inclusive", "exclusive", "exempt"]


@dataclass(frozen=True)
class MarketPolicy:
    id: str
    reviewer: str
    seller: str
    market: str
    audience: str
    purposes: tuple[str, ...]
    currency: str
    minor_unit_exponent: int
    terms: str
    starts_at_ms: int
    expires_at_ms: int
    permitted: bool
    tax_mode: TaxMode | None
    tax_authority: str | None
    contact: str
    cancellation_route: str
    renewal_notice_min_ms: int
    invoice_required: bool = True
    excluded_purposes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Quote:
    workspace: str
    account: str
    order: str
    revision: str
    policy_id: str
    policy_digest: str
    seller: str
    market: str
    audience: str
    purpose: str
    currency: str
    minor_unit_exponent: int
    terms: str
    offered_at_ms: int
    expires_at_ms: int
    list_minor: int
    discount_minor: int
    discount_expires_ms: int | None
    tax_mode: TaxMode
    tax_minor: int | None
    final_minor: int
    cadence: str
    renewal_at_ms: int
    first_renewal_minor: int


@dataclass(frozen=True)
class Consent:
    workspace: str
    account: str
    order: str
    quote_digest: str
    actor: str
    accepted_at_ms: int
    subscription_consent: bool


@dataclass(frozen=True)
class BillingDocument:
    workspace: str
    account: str
    order: str
    id: str
    kind: Literal["invoice", "receipt", "credit"]
    seller: str
    currency: str
    issued_ms: int
    amount_minor: int
    quote_digest: str
    invoice: str | None = None


@dataclass(frozen=True)
class RenewalNotice:
    workspace: str
    account: str
    order: str
    quote_digest: str
    sent_at_ms: int
    due_at_ms: int
    amount_minor: int
    currency: str
    terms: str


@dataclass(frozen=True)
class RenewalCharge:
    workspace: str
    account: str
    order: str
    quote_digest: str
    observed_at_ms: int
    amount_minor: int
    currency: str


@dataclass(frozen=True)
class Cancellation:
    workspace: str
    account: str
    order: str
    actor: str
    effective_at_ms: int


@dataclass(frozen=True)
class Assessment:
    status: Literal["matched", "blocked", "unverified"]
    reasons: tuple[str, ...] = ()
    documented_minor: int | None = None
    credited_minor: int | None = None
    net_documented_minor: int | None = None
    duplicates: int = 0


def policy_digest(policy: MarketPolicy) -> str:
    """Identify the exact effective-dated policy for the independent review allowlist."""
    return digest(["dsi.commercial-market-policy.v1", asdict(policy)])


def quote_digest(q: Quote) -> str:
    """Bind the complete terms, displayed amounts, cadence and first renewal to consent."""
    return digest(["dsi.commercial-quote.v1", asdict(q)])


def _scope(record: Quote | Consent | BillingDocument | RenewalNotice | RenewalCharge | Cancellation) -> tuple[str, str, str]:
    return record.workspace, record.account, record.order


def _check(
    q: Quote,
    c: Consent,
    p: MarketPolicy | None,
    now_ms: int,
    verified_policies: frozenset[str],
) -> Assessment | None:
    if p is None or not p.reviewer or type(p.permitted) is not bool:
        return Assessment("unverified", ("market_policy_unverified",))
    if (p.id, p.seller, p.market, p.audience, p.currency, p.minor_unit_exponent, p.terms) != (
        q.policy_id,
        q.seller,
        q.market,
        q.audience,
        q.currency,
        q.minor_unit_exponent,
        q.terms,
    ):
        return Assessment("blocked", ("policy_scope_mismatch",))
    if (
        not all(is_int(t, 0) for t in (p.starts_at_ms, p.expires_at_ms, q.offered_at_ms, c.accepted_at_ms, now_ms))
        or not p.starts_at_ms <= q.offered_at_ms <= now_ms < p.expires_at_ms
    ):
        return Assessment("unverified", ("policy_expired_or_not_effective",))
    if (
        not all((*_scope(q), q.policy_id, q.seller, q.market, q.terms, p.contact, p.cancellation_route))
        or q.audience not in ("consumer", "business")
        or not isinstance(q.currency, str)
        or not CURRENCY.fullmatch(q.currency)
        or not isinstance(q.revision, str)
        or not REVISION.fullmatch(q.revision)
        or not is_int(q.minor_unit_exponent, 0)
        or q.minor_unit_exponent > 3
        or type(p.minor_unit_exponent) is not int
        or not is_int(p.renewal_notice_min_ms, 1)
        or type(p.invoice_required) is not bool
    ):
        return Assessment("unverified", ("market_terms_unverified",))
    actual_policy = policy_digest(p)
    if actual_policy != q.policy_digest:
        return Assessment("blocked", ("policy_receipt_mismatch",))
    if actual_policy not in verified_policies:
        return Assessment("unverified", ("market_policy_unverified",))
    if not p.permitted or q.purpose in p.excluded_purposes or q.purpose not in p.purposes:
        return Assessment("blocked", ("market_excluded",))
    if not p.tax_authority or p.tax_mode not in ("inclusive", "exclusive", "exempt") or q.tax_mode != p.tax_mode:
        return Assessment("unverified", ("tax_policy_unverified",))
    if not all(is_int(n, 0) for n in (q.list_minor, q.discount_minor, q.tax_minor, q.final_minor, q.first_renewal_minor)):
        return Assessment("unverified", ("unknown_tax_or_minor_units",))
    assert q.tax_minor is not None
    discounted = q.list_minor - q.discount_minor
    expected = discounted + q.tax_minor if q.tax_mode == "exclusive" else discounted
    if (
        discounted < 0
        or not is_int(expected, 0)
        or expected != q.final_minor
        or (q.tax_mode == "inclusive" and q.tax_minor > discounted)
        or (q.tax_mode == "exempt" and q.tax_minor != 0)
    ):
        return Assessment("blocked", ("checkout_total_mismatch",))
    if q.discount_expires_ms is not None and not is_int(q.discount_expires_ms, 0):
        return Assessment("unverified", ("discount_expiry_unverified",))
    if q.discount_minor and (q.discount_expires_ms is None or c.accepted_at_ms >= q.discount_expires_ms):
        return Assessment("blocked", ("discount_expired",))
    if q.cadence not in ("monthly", "annual") or not is_int(q.renewal_at_ms, c.accepted_at_ms + 1):
        return Assessment("unverified", ("renewal_terms_unverified",))
    if (
        not is_int(q.expires_at_ms, 1)
        or not q.offered_at_ms <= c.accepted_at_ms <= now_ms
        or c.accepted_at_ms >= q.expires_at_ms
        or _scope(c) != _scope(q)
        or c.actor != q.account
        or c.subscription_consent is not True
        or c.quote_digest != quote_digest(q)
    ):
        return Assessment("unverified", ("consent_unverified",))
    return None


def assess_order(
    quote: Quote,
    consent: Consent,
    policy: MarketPolicy | None,
    documents: Iterable[BillingDocument],
    *,
    now_ms: int,
    verified_policy_digests: frozenset[str],
) -> Assessment:
    """Reconcile billing documents using currently verified policy digests supplied by the caller."""
    problem = _check(quote, consent, policy, now_ms, verified_policy_digests)
    if problem:
        return problem
    assert policy is not None
    issued: dict[str, set[BillingDocument]] = {}
    duplicates = 0
    reasons: set[str] = set()
    for d in documents:
        if _scope(d) != _scope(quote) or d.seller != quote.seller or d.currency != quote.currency or d.quote_digest != consent.quote_digest:
            reasons.add("document_scope_mismatch")
        elif (
            not isinstance(d.id, str)
            or not d.id
            or not is_int(d.issued_ms, consent.accepted_at_ms)
            or d.issued_ms > now_ms
            or not is_int(d.amount_minor, 0)
            or d.kind not in ("invoice", "receipt", "credit")
            or (d.invoice is not None and not isinstance(d.invoice, str))
        ):
            reasons.add("document_unverified")
        else:
            variants = issued.setdefault(d.id, set())
            if d in variants:
                duplicates += 1
            else:
                if variants:
                    reasons.add("conflicting_document")
                variants.add(d)

    documents_by_id = [next(iter(variants)) for variants in issued.values() if len(variants) == 1]
    invoices = [d for d in documents_by_id if d.kind == "invoice"]
    receipts = [d for d in documents_by_id if d.kind == "receipt"]
    if len(invoices) > 1 or len(receipts) > 1 or (not invoices and (policy.invoice_required or not receipts)):
        reasons.add("invoice_unverified")
    if reasons:
        status: Literal["blocked", "unverified"] = "blocked" if reasons & {"conflicting_document", "document_scope_mismatch"} else "unverified"
        return Assessment(status, tuple(sorted(reasons)), duplicates=duplicates)
    payable = (invoices or receipts)[0]
    if payable.invoice is not None or payable.amount_minor != quote.final_minor:
        return Assessment("blocked", ("invoice_total_mismatch",), duplicates=duplicates)
    if invoices and receipts:
        (receipt,) = receipts
        if receipt.invoice != payable.id or receipt.amount_minor != payable.amount_minor or receipt.issued_ms < payable.issued_ms:
            return Assessment("blocked", ("receipt_unmatched",), duplicates=duplicates)
    credits = [d for d in documents_by_id if d.kind == "credit"]
    if any(d.invoice != payable.id or d.issued_ms < payable.issued_ms or d.amount_minor == 0 for d in credits):
        return Assessment("blocked", ("credit_unmatched",), duplicates=duplicates)
    credited = sum(d.amount_minor for d in credits)
    if credited > payable.amount_minor:
        return Assessment("blocked", ("credit_exceeds_invoice",), duplicates=duplicates)
    return Assessment("matched", (), payable.amount_minor, credited, payable.amount_minor - credited, duplicates)


def assess_renewal(
    quote: Quote,
    consent: Consent,
    policy: MarketPolicy | None,
    notice: RenewalNotice | None,
    cancellation: Cancellation | None,
    *,
    now_ms: int,
    verified_policy_digests: frozenset[str],
    charge: RenewalCharge | None = None,
) -> Assessment:
    """Check the observed first renewal against the accepted future amount and cancellation boundary."""
    problem = _check(quote, consent, policy, now_ms, verified_policy_digests)
    if problem:
        return problem
    assert policy is not None
    if cancellation is not None:
        if _scope(cancellation) != _scope(quote) or cancellation.actor != quote.account or not is_int(cancellation.effective_at_ms, consent.accepted_at_ms):
            return Assessment("unverified", ("cancellation_unverified",))
        if cancellation.effective_at_ms <= quote.renewal_at_ms:
            return Assessment("blocked", ("canceled_before_renewal",))
    if now_ms < quote.renewal_at_ms:
        return Assessment("unverified", ("renewal_not_yet_due",))
    if (
        notice is None
        or _scope(notice) != _scope(quote)
        or notice.quote_digest != consent.quote_digest
        or notice.currency != quote.currency
        or notice.terms != quote.terms
        or notice.due_at_ms != quote.renewal_at_ms
        or not is_int(notice.amount_minor, 0)
        or not is_int(notice.sent_at_ms, consent.accepted_at_ms)
        or notice.sent_at_ms > quote.renewal_at_ms - policy.renewal_notice_min_ms
    ):
        return Assessment("unverified", ("renewal_notice_unverified",))
    if notice.amount_minor != quote.first_renewal_minor:
        return Assessment("blocked", ("renewal_requires_new_consent",))
    if (
        charge is None
        or _scope(charge) != _scope(quote)
        or charge.quote_digest != consent.quote_digest
        or charge.currency != quote.currency
        or not is_int(charge.amount_minor, 0)
        or not is_int(charge.observed_at_ms, quote.renewal_at_ms)
        or charge.observed_at_ms > now_ms
    ):
        return Assessment("unverified", ("renewal_charge_unverified",))
    if charge.amount_minor != notice.amount_minor:
        return Assessment("blocked", ("renewal_requires_new_consent",))
    return Assessment("matched")
