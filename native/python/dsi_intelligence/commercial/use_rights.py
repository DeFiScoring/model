"""Advisory lineage, withdrawal and retention checks over independently verified observations."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import astuple, dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from ..core.canonical import digest
from ..core.kit import is_digest, is_int

PURPOSES = frozenset({"display", "storage", "personal_export", "client_delivery", "api_resale", "hosted_ai", "training"})
REVOCATIONS = frozenset({"source", "grant", "consent", "wallet", "member", "account"})
CATEGORIES = frozenset({"wallet", "report", "logs", "export", "share", "billing", "backup"})


@dataclass(frozen=True)
class Context:
    tenant: str
    subject: str
    actor: str
    role: str
    purpose: str
    recipient: str | None
    checkpoint: int
    now_ms: int
    journal_digest: str = ""
    verified_grants: frozenset[str] = frozenset()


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


def _withdrawals(context: Context, journal: Journal) -> set[tuple[str, str]] | None:
    if (
        not is_int(context.checkpoint, 0)
        or not is_int(journal.checkpoint, 0)
        or context.checkpoint != journal.checkpoint
        or not is_digest(context.journal_digest)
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
    return active if journal_digest(journal) == context.journal_digest else None


def _grant_scope(x: Context | Grant) -> tuple[str, str, str, str, str, str | None]:
    return x.tenant, x.subject, x.actor, x.role, x.purpose, x.recipient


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


def assess(context: Context, journal: Journal, grants: Iterable[Grant], fields: Iterable[Field]) -> Result:
    """Require rights for every ancestor of the proposed projection. Result details contain only reason codes."""
    if (
        not all(_grant_scope(context)[:-1])
        or context.purpose not in PURPOSES
        or (context.purpose == "client_delivery" and not context.recipient)
        or not is_int(context.now_ms, 0)
    ):
        return Result("unverified", ("purpose_scope_unverified",))
    withdrawn = _withdrawals(context, journal)
    if withdrawn is None:
        return Result("unverified", ("withdrawal_checkpoint_unverified",))
    if ("account", context.subject) in withdrawn or ("member", context.actor) in withdrawn:
        return Result("withheld", ("authority_withdrawn",))

    projection: dict[str, Field] = {}
    for field in fields:
        if not field.key or field.key in projection or (field.source is None and not field.inputs):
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

    by_origin: dict[tuple[str, str], list[Grant]] = defaultdict(list)
    seen: dict[str, Grant] = {}
    for g in grants:
        if _grant_scope(g) != _grant_scope(context):
            continue
        if not g.key or (g.key in seen and g != seen[g.key]):
            return Result("unverified", ("conflicting_grant",))
        if g.key not in seen:
            seen[g.key] = g
            if is_int(g.starts_ms, 0) and is_int(g.expires_ms, 1) and grant_digest(g) in context.verified_grants:
                by_origin[g.source, g.version].append(g)
    reasons = set()
    for f in projection.values():
        if f.source is not None:
            reason = _coverage(f, by_origin.get(f.source, ()), withdrawn, context.now_ms)
            if reason:
                reasons.add(reason)
    status = "withheld" if "authority_withdrawn" in reasons else "unverified" if reasons else "supported"
    return Result(status, tuple(sorted(reasons)))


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


def assess_retention(
    inventory: Iterable[Artifact],
    rules: Iterable[RetentionRule],
    *,
    tenant: str,
    subject: str,
    notice: str,
    deleted: bool,
    now_ms: int,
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
    for a in inventory:
        r = by_category[a.category]
        if (
            (a.tenant, a.subject) != (tenant, subject)
            or not r.processor
            or (a.processor, a.notice) != (r.processor, notice)
            or r.notice != notice
            or not is_int(r.retention_ms, 1)
            or not is_int(a.collected_ms, 0)
            or a.collected_ms > now_ms
            or a.state not in ("visible", "restricted", "erased")
        ):
            return Result("unverified", ("retention_policy_unverified",))
        if a.state == "erased":
            continue
        if now_ms - a.collected_ms >= r.retention_ms or (deleted and (a.state != "restricted" or not r.continued_basis)):
            return Result("withheld", ("deletion_or_retention_required",))
    return Result("supported")
