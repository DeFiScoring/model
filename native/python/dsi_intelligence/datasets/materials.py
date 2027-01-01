"""One common form for everything that a dataset can hold: released passages and observed rows.

A passage keeps its admission (#8). Its times and scope come from facts that a person wrote down for exactly this text.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ..core.canonical import digest
from ..core.errors import refuse
from ..core.times import utc_ms
from ..knowledge.release.exclusion import excluded
from .facts import HISTORICAL_OBSERVATION_SCHEMA, SCOPE, check_facts, check_observation

Material = dict[str, Any]
_NOWHERE = dict.fromkeys(SCOPE)


def material_excluded(port: Any, material: Material) -> bool:
    """Apply the shared #227 policy to the source object identity as well as the passage identity."""
    return excluded(port, {**material, "citation": {"source_id": material["source_id"], "object_digest": material["source_digest"]}})


def _by_id(entries: Iterable[Any], check: Any, key: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for x in entries:
        i = check(x)[key]
        if i in out:
            refuse("duplicate_id", key)
        out[i] = x
    return out


def from_view(view: Mapping[str, Any], facts: Iterable[Any]) -> list[Material]:
    """view: a view() of the release store. Its passages are verified, current and permitted for the use of the view.

    A passage without facts, or whose text changed since, keeps its place with `facts: "missing"` or `"other_text"`. The builder
    then leaves it out and names the reason.
    """
    known = _by_id(facts, check_facts, "record_id")
    out = []
    for p in view["passages"]:
        f, c = known.get(p["id"]), p["citation"]
        state = "missing" if f is None else "given" if f["passage_digest"] == p["digest"] else "other_text"
        if f is None or state != "given":
            f = {**dict.fromkeys(("event_at", "published_at", "known_at", "fetched_at", "role", "entity", "correction_of", "group")), "scope": _NOWHERE}
        out.append({
            "id": p["id"], "kind": "passage", "digest": p["digest"], "text": p["text"], "values": None, "facts": state,
            "source_id": c["source_id"], "source_digest": c["object_digest"], "revision": c["revision"], "lineage": sorted({*p["lineage"], c["source_id"]}),
            "depends_on": p["depends_on"], "original_ids": p["original_ids"], "family": p.get("family"), "access_class": p["access_class"],
            "grant": p["grant"], "state": p["source_state"], "decision_checked": p["decision_checked"],
            "supersedes": p["supersedes"], "claim": p.get("claim"), "stance": p.get("stance"), "valid_from": p["valid_from"],
            "review_expires_at": p["review_expires_at"],
            **{k: f[k] for k in ("event_at", "published_at", "known_at", "fetched_at", "role", "entity", "scope", "correction_of", "group")},
        })
    return out


def from_observations(rows: Iterable[Any], *, grants: Iterable[Mapping[str, Any]], role: str) -> list[Material]:
    """grants: one dsi.grant.v1 for each source. Which of two applies would be a decision, so two are refused."""
    of: dict[str, Any] = {}
    for g in grants:
        if g.get("source_id") in of:
            refuse("several_grants")
        of[g.get("source_id")] = g  # type: ignore[index]
    out = []
    parsed = _by_id(rows, check_observation, "id")
    for r in parsed.values():
        historical = r["schema"] == HISTORICAL_OBSERVATION_SCHEMA
        parent = parsed.get(r["correction_of"])
        if historical and parent is not None and (
            any(parent[k] != r[k] for k in ("entity", "scope")) or utc_ms(parent["known_at"]) >= utc_ms(r["known_at"])
        ):
            refuse("observation_malformed", "correction lineage")
        out.append({
            "id": r["id"], "kind": "observation", "digest": digest(r["values"]), "text": None,
            "values": {"values": r["values"], "missing": r["missing"]}, "facts": "given",
            "source_id": r["source_id"], "source_digest": r["source_digest"], "revision": None, "lineage": [r["source_id"]], "depends_on": [],
            "original_ids": [], "family": None, "access_class": None, "grant": of.get(r["source_id"]), "state": "unclassified", "decision_checked": False,
            "supersedes": [], "claim": None, "stance": None, "valid_from": None, "review_expires_at": None, "published_at": None, "role": role,
            **{k: r[k] for k in ("event_at", "known_at", "fetched_at", "entity", "scope", "correction_of", "group")},
            **({k: r[k] for k in ("published_at", "revision", "block")} if historical else {}),
        })
    return out
