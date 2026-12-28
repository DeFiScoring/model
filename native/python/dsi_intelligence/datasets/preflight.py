"""Says what imported passages still need before they can be in a dataset, and which parts of the corpus are empty.

It reads candidates of the intake (#7), before any admission. It decides nothing.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from ..core.errors import DsiError, refuse
from ..core.times import utc_ms
from ..knowledge.release.exclusion import excluded
from ..knowledge.release.record import check_grant, record_id
from .build import PURPOSES, right_problem
from .facts import ROLES, check_facts


def _grant_of(sources: tuple[Any, ...], grants: Iterable[Mapping[str, Any]]) -> tuple[Any, str | None]:
    own = [g for g in grants if g["source_id"] in sources]
    if len(own) != 1:
        return None, "several_grants" if own else "no_grant"
    try:
        return check_grant(own[0]), None
    except DsiError as e:
        return None, e.code


def preflight(
    *, candidates: Iterable[Mapping[str, Any]], grants: Iterable[Any], facts: Iterable[Any], exclusion: Any, grant_purpose: str, audience: str, at: str,
) -> dict[str, Any]:
    """One line for each passage. `ready` lists the purposes for which only the admission and the release are missing.

    coverage: for each specialist role and purpose, how many passages are ready. Zero is written out, because an empty part of
    the corpus is the main finding of a preflight.
    """
    now = utc_ms(at)
    if now is None:
        refuse("as_of_required")
    grants = list(grants)
    if any(not isinstance(g, dict) or "source_id" not in g for g in grants):
        refuse("grant_malformed")
    known = {check_facts(f)["record_id"]: f for f in facts}
    lines = []
    coverage = {role: dict.fromkeys(PURPOSES, 0) for role in ROLES}
    for c in candidates:
        i = record_id(c)
        if excluded(exclusion, c):
            # Nothing else is said about evaluation material.
            lines.append({"record_id": i, "status": "quarantined", "missing": ["evaluation_material"], "ready": []})
            continue
        f, sources = known.get(i), (c["citation"]["source_id"], c.get("parent_source_id"))
        grant, why = _grant_of(sources, grants)
        missing = [why] if why else []
        if c["access_class"] == "withheld":
            missing.append("access_class_withheld")
        if f is None:
            missing.append("facts_missing")
        elif f["passage_digest"] != c["passage_digest"]:
            missing.append("facts_other_text")
        elif f["known_at"] is None:
            missing.append("known_time_unknown")
        refused = {} if grant is None else {
            p: right_problem(grant, sources, purpose=p, grant_purpose=fixed or grant_purpose, audience=audience, at=now) for p, (_, fixed) in PURPOSES.items()
        }
        ready = [] if missing else [p for p, r in refused.items() if r is None]
        for p in ready:
            coverage[f["role"]][p] += 1  # type: ignore[index]
        lines.append({
            "record_id": i, "source_id": c["citation"]["source_id"], "status": "ready" if ready else "waiting", "missing": missing, "ready": ready,
            "refused": {p: r for p, r in refused.items() if r},
        })
    return {
        "schema": "dsi.dataset-preflight.v1", "at": at, "passages": len(lines), "status": dict(Counter(x["status"] for x in lines)),
        "missing": dict(Counter(m for x in lines for m in x["missing"])), "coverage": coverage,
        "empty_roles": [r for r, by in coverage.items() if not any(by.values())], "lines": lines,
    }
