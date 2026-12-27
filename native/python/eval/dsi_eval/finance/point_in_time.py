"""Bitemporal reads. Every observation has the time it describes (`as_of`) and the time it became available (`known_at`).

A replay at a cutoff uses only what was known then, so a late revision cannot reach back in time.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, order
from ..core.exact import is_exact
from ..core.times import utc_ms
from .values import MISSING, get, keys, known, whole

FIELDS = ("id", "entity", "field", "value", "unit", "as_of", "known_at", "source", "revision")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]*")
Row = Mapping[str, Any]


def _named(value: Any) -> bool:
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def observation_problems(o: Any) -> list[str]:
    missing = [f"missing:{k}" for k in FIELDS if get(o, k) is MISSING]
    if missing:
        return missing
    out = []
    if not all(isinstance(o[k], str) for k in ("id", "entity", "field")):
        out.append("name_invalid")  # the reference compared other types without a defined order
    as_of, known_at = utc_ms(o["as_of"]), utc_ms(o["known_at"])
    if as_of is None or known_at is None:
        out.append("time_invalid")
    elif known_at < as_of:
        out.append("known_before_it_happened")
    if not whole(o["revision"]):
        out.append("revision_invalid")
    if not o["unit"]:
        out.append("unit_missing")
    if isinstance(o["value"], int | float) and not isinstance(o["value"], bool) and not whole(abs(o["value"])):
        out.append("inexact_value")  # decimals travel as text
    return out


def observation_digest(o: Row) -> str:
    return digest({k: o[k] for k in FIELDS})


def as_known(observations: Sequence[Row], *, entity: str, field: str, as_of: str, known_by: str) -> dict[str, Any] | None:
    """The observation in force at the cutoffs, None, or {"conflict": ids}. A null value is an explicit withdrawal."""
    at, by = utc_ms(as_of), utc_ms(known_by)
    if at is None or by is None:
        raise TypeError("cutoffs must be UTC timestamps")
    rows = [(o, utc_ms(o["as_of"]), utc_ms(o["known_at"])) for o in observations if o["entity"] == entity and o["field"] == field]
    seen = [(o, a) for o, a, k in rows if a is not None and k is not None and a <= at and k <= by]
    if not seen:
        return None
    seen.sort(key=lambda x: (-x[1], -x[0]["revision"], order(x[0]["id"])))
    first = seen[0][0]
    top = [o for o, _ in seen if o["as_of"] == first["as_of"] and o["revision"] == first["revision"]]
    if len({digest([o["value"], o["unit"]]) for o in top}) > 1:
        return {"conflict": [o["id"] for o in top]}
    return dict(first)


def _member_problem(m: Any, i: int) -> str | None:
    entity, delisted, learned = get(m, "entity"), get(m, "delisted_at"), get(m, "delisting_known_at")
    name = i if entity is MISSING or entity is None else entity
    unknown = learned is not None if delisted is None else utc_ms(learned) is None
    if utc_ms(get(m, "listing_known_at")) is None or unknown:
        return f"cohort_known_at_invalid:{name}"
    if not _named(entity):
        return f"cohort_member_invalid:{i}"
    start, end = utc_ms(get(m, "eligible_from")), math.inf if delisted is None else utc_ms(delisted)
    return f"cohort_interval_invalid:{entity}" if start is None or end is None or end <= start else None


def cohort_problems(cohort: Any) -> list[str]:
    """A date that cannot be read would drop a member without a word, so it stops everything."""
    members = get(cohort, "members")
    if not isinstance(members, list):
        return ["cohort_invalid"]
    return [p for i, m in enumerate(members) if (p := _member_problem(m, i)) is not None]


def _rule_valid(name: Any, rule: Any) -> bool:
    age = get(rule, "max_age_s")
    return _named(name) and bool(known(rule, "unit")) and get(rule, "type") in (MISSING, "number", "text") and (age is MISSING or whole(age))


def field_rule_problems(fields: Any) -> list[str]:
    """What a manifest declares about one field. Values are exact numbers unless it says "type": "text"."""
    return [f"field_rule_invalid:{k}" for k in keys(fields) if not _rule_valid(k, fields[k])]


def eligible_at(cohort: Any, as_of: str, known_by: str | None = None) -> list[str]:
    """Members listed at `as_of` as far as was known at `known_by`. A delisting that came or was recorded later removes nobody."""
    at, by, bad = utc_ms(as_of), utc_ms(as_of if known_by is None else known_by), cohort_problems(cohort)
    if at is None or by is None or bad:
        raise TypeError(f"cohort: {', '.join(bad) or 'time'}")

    def past(m: Row, happened: str, learned: str) -> bool:
        a, k = utc_ms(m[happened]), utc_ms(m[learned])
        return a is not None and k is not None and a <= at and k <= by

    listed = {m["entity"] for m in cohort["members"] if past(m, "eligible_from", "listing_known_at") and not past(m, "delisted_at", "delisting_known_at")}
    return sorted(listed, key=order)


def _gap(o: dict[str, Any] | None, rule: Row, as_of: str) -> str | None:
    if o is None:
        return "missing"
    if "conflict" in o:
        return "conflicting"
    if o["value"] is None:
        return "withdrawn"
    if o["unit"] != rule["unit"]:
        return "wrong_unit"
    if not (isinstance(o["value"], str) if rule.get("type") == "text" else is_exact(o["value"])):
        return "unusable"
    age = (utc_ms(as_of) or 0) - (utc_ms(o["as_of"]) or 0)
    return "stale" if "max_age_s" in rule and age > rule["max_age_s"] * 1000 else None


def reconstruct(*, observations: Sequence[Row], cohort: Any, fields: Mapping[str, Row], as_of: str, known_by: str) -> dict[str, Any]:
    """Inputs of every eligible entity. Nothing is filled in: a value that cannot be used becomes a named gap."""
    invalid = [f"{'?' if known(o, 'id') is None else known(o, 'id')}:{p}" for o in observations for p in observation_problems(o)]
    ids = [known(o, "id") for o in observations]
    if len({i if isinstance(i, str) else repr(i) for i in ids}) != len(ids):
        invalid.append("duplicate_observation_id")
    invalid += cohort_problems(cohort) + field_rule_problems(fields)
    if invalid:
        return {"ok": False, "problems": sorted(invalid, key=order), "entities": None}
    entities: dict[str, Any] = {}
    for entity in eligible_at(cohort, as_of, known_by):
        inputs, provenance, gaps = {}, {}, {}
        for field, rule in fields.items():
            o = as_known(observations, entity=entity, field=field, as_of=as_of, known_by=known_by)
            why = _gap(o, rule, as_of)
            if why or o is None:
                gaps[field] = why
            else:
                inputs[field] = o["value"]
                provenance[field] = {"observation": o["id"], "digest": observation_digest(o), "as_of": o["as_of"], "known_at": o["known_at"]}
        entities[entity] = {"inputs": inputs, "provenance": provenance, "gaps": gaps}
    return {"ok": True, "problems": [], "entities": entities}
