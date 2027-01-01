"""Offline agreement checks for commercial promises, rights, usage, enforcement and release evidence."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from typing import Literal

from ..core.kit import is_int

Audience = Literal["personal", "advisor", "enterprise"]
Purpose = Literal["personal", "professional", "client_delivery"]
LimitKind = Literal["capped", "disabled", "metered", "negotiated", "unbounded", "absent"]
SURFACES = ("promise", "entitlement", "usage", "enforcement", "release")
PLANS = ("free", "pro", "plus", "enterprise")
WINDOWS = ("cardinality", "rolling_day", "rolling_30_days", "calendar_month", "per_request")
REVISION = re.compile(r"[a-f0-9]{40}")
REMEDIES = {
    "promise": "clarify_or_withdraw_promise",
    "entitlement": "align_policy_or_obtain_licence",
    "usage": "align_display_with_usage_window",
    "enforcement": "align_effective_enforcement",
    "release": "verify_release_or_withdraw_claim",
}


@dataclass(frozen=True)
class Scope:
    plan: str
    workspace: str
    member: str
    role: str
    audience: Audience
    purpose: Purpose
    feature: str


@dataclass(frozen=True)
class Limit:
    kind: LimitKind
    unit: str
    window: str
    cap: int | None


@dataclass(frozen=True)
class Catalog:
    revision: str
    limits: Mapping[tuple[str, str], Limit]


@dataclass(frozen=True)
class Usage:
    scope: Scope
    revision: str
    unit: str
    window: str
    used: int
    observed_ms: int
    window_end_ms: int


@dataclass(frozen=True)
class Override:
    scope: Scope
    revision: str
    starts_at_ms: int
    expires_at_ms: int
    limit: Limit
    issuer: str


@dataclass(frozen=True)
class QuotaResult:
    status: Literal["allow", "deny", "unverified"]
    reason: str


def _valid_scope(scope: Scope, revision: str) -> bool:
    return (
        scope.plan in PLANS
        and isinstance(revision, str)
        and REVISION.fullmatch(revision) is not None
        and scope.audience in ("personal", "advisor", "enterprise")
        and scope.purpose in ("personal", "professional", "client_delivery")
        and all(isinstance(part, str) and part for part in (scope.workspace, scope.member, scope.role, scope.feature))
    )


def _valid(limit: Limit) -> bool:
    if not isinstance(limit.unit, str) or not limit.unit or limit.window not in WINDOWS:
        return False
    if limit.kind == "capped":
        return is_int(limit.cap, 0)
    return limit.kind in ("disabled", "metered", "negotiated", "unbounded", "absent") and limit.cap is None


def _fresh(start: int, end: int, now: int) -> bool:
    return is_int(start, 0) and is_int(end, 0) and is_int(now, 0) and start <= now < end


def quota(
    scope: Scope,
    catalog: Catalog,
    usage: Usage,
    quantity: int,
    *,
    revision: str,
    now_ms: int,
    override: Override | None = None,
    authorized_issuers: frozenset[str] = frozenset(),
) -> QuotaResult:
    """Check added units against a current usage observation for this exact scope."""
    if not is_int(quantity, 0):
        return QuotaResult("unverified", "invalid_quantity")
    if not _valid_scope(scope, revision):
        return QuotaResult("unverified", "unknown_scope")
    if catalog.revision != revision:
        return QuotaResult("unverified", "catalog_revision_mismatch")
    limit = catalog.limits.get((scope.plan, scope.feature))
    if limit is None:
        return QuotaResult("unverified", "unknown_limit")
    if not _valid(limit):
        return QuotaResult("unverified", "invalid_limit")
    if override is not None:
        if (
            limit.kind != "negotiated"
            or override.scope != scope
            or override.revision != revision
            or override.issuer not in authorized_issuers
            or not _fresh(override.starts_at_ms, override.expires_at_ms, now_ms)
            or override.limit.kind != "capped"
            or not _valid(override.limit)
            or (override.limit.unit, override.limit.window) != (limit.unit, limit.window)
        ):
            return QuotaResult("unverified", "override_unverified")
        limit = override.limit
    if limit.kind == "disabled":
        return QuotaResult("deny", "feature_disabled")
    if limit.kind == "absent":
        return QuotaResult("unverified", "unknown_limit")
    if limit.kind == "metered":
        return QuotaResult("unverified", "separate_metered_authority_required")
    if limit.kind == "negotiated":
        return QuotaResult("unverified", "contract_override_required")
    if (
        usage.scope != scope
        or usage.revision != revision
        or (usage.unit, usage.window) != (limit.unit, limit.window)
        or not is_int(usage.used, 0)
        or not _fresh(usage.observed_ms, usage.window_end_ms, now_ms)
    ):
        return QuotaResult("unverified", "usage_unverified")
    if limit.kind == "unbounded":
        return QuotaResult("allow", "explicit_unbounded_limit")
    assert limit.cap is not None
    return QuotaResult("allow", "within_limit") if usage.used + quantity <= limit.cap else QuotaResult("deny", "limit_exceeded")


@dataclass(frozen=True)
class Terms:
    availability: Literal["available", "beta", "contract", "unavailable"]
    rollout_enabled: bool
    use_right: Literal["personal", "professional", "client_delivery", "undetermined"]
    cancellation_effect: Literal["preserve_existing", "period_end", "immediate", "undetermined"]
    limit: Limit


def _valid_terms(terms: Terms) -> bool:
    return (
        terms.availability in ("available", "beta", "contract", "unavailable")
        and type(terms.rollout_enabled) is bool
        and terms.use_right in ("personal", "professional", "client_delivery", "undetermined")
        and terms.cancellation_effect in ("preserve_existing", "period_end", "immediate", "undetermined")
        and _valid(terms.limit)
    )


@dataclass(frozen=True)
class Observation:
    surface: str
    scope: Scope
    revision: str
    captured_at_ms: int
    expires_at_ms: int
    terms: Terms
    version: Literal[1] = 1


@dataclass(frozen=True)
class Comparison:
    status: Literal["match", "mismatch", "unverified"]
    reasons: tuple[str, ...]
    remedies: tuple[str, ...]


def compare(
    scope: Scope,
    expected: Terms,
    observations: Iterable[Observation],
    *,
    revision: str,
    now_ms: int,
) -> Comparison:
    """An offer matches only when every required surface supplies current terms for the same scope."""
    if not _valid_scope(scope, revision) or not _valid_terms(expected):
        return Comparison("unverified", ("offer:invalid_scope_or_terms",), ("obtain_reviewed_offer_evidence",))
    seen: dict[str, set[Terms]] = {surface: set() for surface in SURFACES}
    for x in observations:
        if (
            x.surface in seen
            and x.scope == scope
            and x.revision == revision
            and is_int(x.version, 1)
            and x.version == 1
            and _fresh(x.captured_at_ms, x.expires_at_ms, now_ms)
            and _valid_terms(x.terms)
        ):
            seen[x.surface].add(x.terms)
    missing, differences, remedies = set(), set(), set()
    for surface, values in seen.items():
        if not values:
            missing.add(f"{surface}:missing_or_stale")
        elif len(values) != 1:
            missing.add(f"{surface}:conflicting_observations")
        else:
            (observed,) = values
            changes = [f"{surface}:{field.name}_mismatch" for field in fields(Terms) if getattr(observed, field.name) != getattr(expected, field.name)]
            if changes:
                differences.update(changes)
                remedies.add(REMEDIES[surface])
    if scope.purpose == "client_delivery" and expected.use_right != "client_delivery":
        differences.add("offer:client_delivery_licence_missing")
        remedies.add("align_policy_or_obtain_licence")
    elif expected.use_right == "personal" and (scope.audience != "personal" or scope.purpose == "professional"):
        differences.add("offer:professional_licence_missing")
        remedies.add("align_policy_or_obtain_licence")
    if expected.availability == "available" and expected.rollout_enabled and expected.limit.kind == "disabled":
        differences.add("offer:available_with_disabled_limit")
        remedies.add("align_effective_enforcement")
    if (
        expected.availability != "available"
        or expected.rollout_enabled is not True
        or expected.use_right == "undetermined"
        or expected.cancellation_effect == "undetermined"
        or expected.limit.kind in ("negotiated", "absent")
    ):
        missing.add("offer:conditional_or_unknown")
    if missing:
        remedies.add("obtain_reviewed_offer_evidence")
    status: Literal["match", "mismatch", "unverified"] = "mismatch" if differences else "unverified" if missing else "match"
    return Comparison(status, tuple(sorted(missing | differences)), tuple(sorted(remedies)))
