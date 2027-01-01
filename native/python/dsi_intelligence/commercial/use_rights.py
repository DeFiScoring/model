"""Advisory lineage, withdrawal and retention checks over independently verified observations."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from ..core.canonical import digest
from ..core.kit import is_digest, is_int

PURPOSES = frozenset(
    {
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
    }
)
REVOCATIONS = frozenset({"source", "grant", "consent", "wallet", "member", "account", "artifact"})
CATEGORIES = frozenset({"wallet", "report", "logs", "export", "share", "billing", "backup"})


@dataclass(frozen=True)
class Context:
    tenant: str
    subject: str
    actor: str
    role: str
    purpose: str
    recipient: str | None
    now_ms: int


@dataclass(frozen=True)
class Grant:
    key: str
    source: str
    version: str
    tenant: str
    subject: str
    actor: str
    role: str
    purpose: str
    recipient: str | None
    consent: str
    wallet_link: str
    starts_ms: int
    expires_ms: int
    requires_attribution: bool


def grant_digest(grant: Grant) -> str:
    return digest(["dsi.commercial-source-grant.v1", list(astuple(grant))])


@dataclass(frozen=True)
class Field:
    key: str
    source: tuple[str, str] | None
    inputs: tuple[str, ...]
    attributed: bool


@dataclass(frozen=True)
class Projection:
    """Reviewed lineage and content identity for one report, cache entry or export."""

    content_digest: str
    fields: tuple[Field, ...]
    replaces: str | None = None


@dataclass(frozen=True)
class Standing:
    """A current independent reading supplied separately from restored artifacts and journals."""

    checkpoint: int
    journal_digest: str
    checked_at_ms: int
    expires_ms: int
    projection_digest: str
    verified_grants: frozenset[str]


@dataclass(frozen=True)
class Withdrawal:
    sequence: int
    tenant: str
    kind: str
    subject: str
    effective_ms: int


@dataclass(frozen=True)
class Journal:
    checkpoint: int
    withdrawals: tuple[Withdrawal, ...]


def journal_digest(journal: Journal) -> str:
    """Commit the reviewed withdrawal horizon and ordered events, including an empty horizon."""
    return digest(["dsi.commercial-withdrawals.v1", journal.checkpoint, [list(astuple(w)) for w in journal.withdrawals]])


@dataclass(frozen=True)
class Result:
    status: Literal["supported", "unverified", "withheld"]
    reasons: tuple[str, ...] = ()


def _withdrawals(context: Context, standing: Standing, journal: Journal) -> set[tuple[str, str]] | None:
    if (
        not is_int(standing.checkpoint, 0)
        or not is_int(journal.checkpoint, 0)
        or standing.checkpoint != journal.checkpoint
        or not is_digest(standing.journal_digest)
    ):
        return None
    last = 0
    active: set[tuple[str, str]] = set()
    for w in journal.withdrawals:
        if (
            not is_int(w.sequence, last + 1)
            or w.sequence > journal.checkpoint
            or not is_int(w.effective_ms, 0)
            or w.kind not in REVOCATIONS
            or not w.tenant
            or not w.subject
        ):
            return None
        last = w.sequence
        if w.tenant == context.tenant and w.effective_ms <= context.now_ms:
            active.add((w.kind, w.subject))
    return active if journal_digest(journal) == standing.journal_digest else None


def _grant_scope(x: Context | Grant) -> tuple[str, str, str, str, str, str | None]:
    return x.tenant, x.subject, x.actor, x.role, x.purpose, x.recipient


def projection_digest(context: Context, projection: Projection) -> str:
    """Bind the full reviewed lineage and bytes to this exact actor, purpose and recipient."""
    return digest(["dsi.commercial-projection.v1", _grant_scope(context), list(astuple(projection))])


def _coverage(field: Field, grants: Iterable[Grant], withdrawn: set[tuple[str, str]], now_ms: int) -> str | None:
    reasons = set()
    for g in grants:
        if any(
            (kind, key) in withdrawn
            for kind, key in (
                ("source", g.source),
                ("grant", g.key),
                ("consent", g.consent),
                ("wallet", g.wallet_link),
            )
        ):
            reasons.add("authority_withdrawn")
        elif not g.consent or not g.wallet_link or not is_int(g.starts_ms, 0) or not is_int(g.expires_ms, 1) or not g.starts_ms <= now_ms < g.expires_ms:
            reasons.add("grant_not_current")
        elif type(g.requires_attribution) is not bool or (g.requires_attribution and field.attributed is not True):
            reasons.add("source_attribution_missing")
        else:
            return None
    return next((r for r in ("authority_withdrawn", "source_attribution_missing", "grant_not_current") if r in reasons), "source_grant_unverified")


def assess(
    context: Context,
    journal: Journal,
    grants: Iterable[Grant],
    artifact: Projection,
    *,
    observed_content_digest: str,
    standing: Standing | None,
) -> Result:
    """Check current standing, observed content and all ancestors before each use or delivery."""
    if (
        not all(isinstance(part, str) and part for part in _grant_scope(context)[:-1])
        or context.purpose not in PURPOSES
        or (context.recipient is not None and (not isinstance(context.recipient, str) or not context.recipient))
        or (context.purpose == "client_delivery" and context.recipient is None)
        or (context.purpose == "personal_export" and context.recipient not in (None, context.subject))
        or not is_int(context.now_ms, 0)
    ):
        return Result("unverified", ("purpose_scope_unverified",))
    if (
        standing is None
        or not is_int(standing.checked_at_ms, 0)
        or not is_int(standing.expires_ms, 1)
        or standing.checked_at_ms != context.now_ms
        or context.now_ms >= standing.expires_ms
    ):
        return Result("unverified", ("standing_not_current",))
    withdrawn = _withdrawals(context, standing, journal)
    if withdrawn is None:
        return Result("unverified", ("withdrawal_checkpoint_unverified",))
    if ("account", context.subject) in withdrawn or ("member", context.actor) in withdrawn:
        return Result("withheld", ("authority_withdrawn",))
    if not is_digest(artifact.content_digest) or artifact.content_digest != observed_content_digest:
        return Result("withheld", ("artifact_content_mismatch",))
    if artifact.replaces is not None and not is_digest(artifact.replaces):
        return Result("unverified", ("lineage_unverified",))

    projection: dict[str, Field] = {}
    for field in artifact.fields:
        if (
            not field.key
            or field.key in projection
            or (field.source is None and not field.inputs)
            or type(field.attributed) is not bool
            or len(set(field.inputs)) != len(field.inputs)
        ):
            return Result("unverified", ("lineage_unverified",))
        if field.source is not None and (len(field.source) != 2 or not field.source[0] or not is_digest(field.source[1])):
            return Result("unverified", ("lineage_unverified",))
        projection[field.key] = field
    if not projection or any(parent not in projection for f in projection.values() for parent in f.inputs):
        return Result("unverified", ("lineage_unverified",))
    try:
        TopologicalSorter({f.key: f.inputs for f in projection.values()}).prepare()
    except CycleError:
        return Result("unverified", ("lineage_unverified",))

    manifest = projection_digest(context, artifact)
    if ("artifact", manifest) in withdrawn:
        return Result("withheld", ("authority_withdrawn",))
    if manifest != standing.projection_digest:
        return Result("unverified", ("projection_not_current",))

    by_origin: dict[tuple[str, str], list[Grant]] = defaultdict(list)
    seen: dict[str, Grant] = {}
    for g in grants:
        if _grant_scope(g) != _grant_scope(context):
            continue
        if not g.key or (g.key in seen and g != seen[g.key]):
            return Result("unverified", ("conflicting_grant",))
        if g.key not in seen:
            seen[g.key] = g
            if is_int(g.starts_ms, 0) and is_int(g.expires_ms, 1) and grant_digest(g) in standing.verified_grants:
                by_origin[g.source, g.version].append(g)
    checked: dict[tuple[tuple[str, str], bool], str | None] = {}
    for f in projection.values():
        if f.source is not None:
            key = f.source, f.attributed
            if key not in checked:
                checked[key] = _coverage(f, by_origin.get(f.source, ()), withdrawn, context.now_ms)
    reasons = {reason for reason in checked.values() if reason}
    if not reasons:
        return Result("supported")
    if reasons & {"authority_withdrawn", "source_attribution_missing", "grant_not_current"}:
        return Result("withheld", tuple(sorted(reasons)))
    return Result("unverified", tuple(sorted(reasons)))


@dataclass(frozen=True)
class Artifact:
    tenant: str
    subject: str
    category: str
    processor: str
    notice: str
    collected_ms: int
    state: Literal["visible", "restricted", "erased"]


@dataclass(frozen=True)
class RetentionRule:
    category: str
    processor: str
    notice: str
    retention_ms: int
    continued_basis: str | None


def retention_rule_digest(rule: RetentionRule) -> str:
    return digest(["dsi.commercial-retention-rule.v1", list(astuple(rule))])


def assess_retention(
    inventory: Iterable[Artifact],
    rules: Iterable[RetentionRule],
    *,
    tenant: str,
    subject: str,
    notice: str,
    deleted: bool,
    now_ms: int,
    verified_rules: frozenset[str],
) -> Result:
    """A retained record needs a reviewed basis, a current notice and access restriction after deletion."""
    if not tenant or not subject or not is_digest(notice) or not is_int(now_ms, 0) or type(deleted) is not bool:
        return Result("unverified", ("retention_policy_unverified",))
    inventory, rules = tuple(inventory), tuple(rules)
    if len(inventory) != len(CATEGORIES) or len(rules) != len(CATEGORIES):
        return Result("unverified", ("inventory_incomplete",))
    by_category = {r.category: r for r in rules}
    if set(by_category) != CATEGORIES or {a.category for a in inventory} != CATEGORIES:
        return Result("unverified", ("inventory_incomplete",))
    reasons = set()
    for a in inventory:
        r = by_category[a.category]
        if (
            (a.tenant, a.subject) != (tenant, subject)
            or not r.processor
            or (a.processor, a.notice) != (r.processor, notice)
            or r.notice != notice
            or not is_int(r.retention_ms, 1)
            or retention_rule_digest(r) not in verified_rules
            or not is_int(a.collected_ms, 0)
            or a.collected_ms > now_ms
            or a.state not in ("visible", "restricted", "erased")
        ):
            reasons.add("retention_policy_unverified")
        elif a.state != "erased" and (now_ms - a.collected_ms >= r.retention_ms or (deleted and (a.state != "restricted" or not r.continued_basis))):
            reasons.add("deletion_or_retention_required")
    if not reasons:
        return Result("supported")
    if "deletion_or_retention_required" in reasons:
        return Result("withheld", tuple(sorted(reasons)))
    return Result("unverified", tuple(sorted(reasons)))
