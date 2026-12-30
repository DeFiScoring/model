"""Says what imported passages still need before they can be in a dataset, and which parts of the corpus are empty.

It reads candidates of the intake (#7), before any admission. It decides nothing.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from ..core.errors import DsiError, refuse
from ..core.times import utc_ms
from ..knowledge.release.exclusion import excluded
from ..knowledge.release.record import check_grant, record_id
from .build import PURPOSES, right_problem
from .facts import ROLES, check_facts


def _grant_of(sources: set[str], grants: Mapping[str, list[Any]]) -> tuple[Any, str | None]:
    own = [g for source in sources for g in grants.get(source, ())]
    if len(own) != 1:
        return None, "several_grants" if own else "no_grant"
    try:
        return check_grant(own[0]), None
    except DsiError as e:
        return None, e.code


def preflight(
    *, candidates: Iterable[Mapping[str, Any]], grants: Iterable[Any], facts: Iterable[Any], exclusion: Any, grant_purpose: str, audience: str, at: str,
    withdrawn: Iterable[str] = (),
) -> dict[str, Any]:
    """One line for each passage. `ready` lists the purposes for which only the admission and the release are missing.

    coverage: for each specialist role and purpose, how many passages are ready. Zero is written out, because an empty part of
    the corpus is the main finding of a preflight.
    """
    now = utc_ms(at)
    if now is None:
        refuse("as_of_required")
    by_source: dict[str, list[Any]] = defaultdict(list)
    for grant in grants:
        if not isinstance(grant, dict) or not isinstance(grant.get("source_id"), str):
            refuse("grant_malformed")
        by_source[grant["source_id"]].append(grant)
    known = {}
    for fact in facts:
        id = check_facts(fact)["record_id"]
        if id in known:
            refuse("duplicate_id")
        known[id] = fact
    if isinstance(withdrawn, str | bytes):
        refuse("dataset_input", "withdrawn")
    gone = set(withdrawn)
    lines = []
    coverage = {role: dict.fromkeys(PURPOSES, 0) for role in ROLES}
    counts = {p: dict.fromkeys(("discovered", "eligible", "duplicates", "denied", "expired", "withdrawn", "quarantined"), 0) for p in PURPOSES}
    seen: dict[str, set[str]] = {p: set() for p in PURPOSES}
    for c in candidates:
        i = record_id(c)
        sources = {c["citation"]["source_id"]}
        if isinstance(parent := c.get("parent_source_id"), str):
            sources.add(parent)
        for total in counts.values():
            total["discovered"] += 1
        if excluded(exclusion, c):
            # Nothing else is said about evaluation material.
            for total in counts.values():
                total["quarantined"] += 1
            lines.append({"record_id": i, "status": "quarantined", "missing": ["evaluation_material"], "ready": []})
            continue
        if not gone.isdisjoint((i, c.get("candidate_id"), *sources)):
            for total in counts.values():
                total["withdrawn"] += 1
            lines.append({"record_id": i, "status": "withdrawn", "missing": ["withdrawn"], "ready": []})
            continue
        f = known.get(i)
        grant, why = _grant_of(sources, by_source)
        missing = [why] if why else []
        if c["access_class"] == "withheld":
            missing.append("access_class_withheld")
        if f is None:
            missing.append("facts_missing")
        elif f["passage_digest"] != c["passage_digest"]:
            missing.append("facts_other_text")
        elif f["known_at"] is None:
            missing.append("known_time_unknown")
        elif utc_ms(f["known_at"]) > now:
            missing.append("not_yet_known")
        refused = {} if grant is None else {
            p: right_problem(grant, sources, purpose=p, grant_purpose=fixed or grant_purpose, audience=audience, at=now) for p, (_, fixed) in PURPOSES.items()
        }
        ready = [] if missing else [p for p, r in refused.items() if r is None]
        ended = grant is not None and utc_ms(grant["expires_at"]) <= now
        for p, total in counts.items():
            if p in ready:
                coverage[f["role"]][p] += 1  # type: ignore[index]
                total["eligible"] += 1
                content = c["passage_digest"]
                total["duplicates"] += content in seen[p]
                seen[p].add(content)
            elif not missing and ended and refused.get(p) == "grant_expired":
                total["expired"] += 1
            else:
                total["denied"] += 1
        lines.append({
            "record_id": i, "source_id": c["citation"]["source_id"], "status": "ready" if ready else "waiting", "missing": missing, "ready": ready,
            "refused": {p: r for p, r in refused.items() if r},
        })
    return {
        "schema": "dsi.dataset-preflight.v1", "at": at, "passages": len(lines), "status": dict(Counter(x["status"] for x in lines)),
        "missing": dict(Counter(m for x in lines for m in x["missing"])), "coverage": coverage, "by_purpose": counts,
        "empty_roles": [r for r, by in coverage.items() if not any(by.values())], "lines": lines,
    }
