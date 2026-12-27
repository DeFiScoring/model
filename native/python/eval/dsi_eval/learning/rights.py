"""Which records may be used for which purpose.

A right is specific to a purpose and does not follow from another one: permission to retrieve a text is not permission
to train on it. A record is only as usable as its whole ancestry, and anything unknown is a refusal.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, is_digest, order, seal
from ..core.times import utc_ms
from ..protocol.holdout import is_identity
from ..protocol.values import among, get, in_order, is_list, own

Json = dict[str, Any]

#: Where admitted material may come from. Anything else, benchmark material included, is refused.
ORIGINS = ("synthetic", "authored", "public-source")
PURPOSES = ("retrieve", "tool-fixture", "prompt-example", "train-experiment")
#: Terms that are known to allow reuse with at most attribution. Any other text, such as "none" or "unknown", is a
#: refusal. A licence alone is not enough: the right for the purpose is checked separately.
LICENCES = ("own-work", "CC0-1.0", "CC-BY-4.0", "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause")


def _licence_problems(licence: Any) -> list[str]:
    if not licence:
        return ["licence_missing"]
    return [] if among(licence, LICENCES) else ["licence_not_recognised"]


def _consent_problems(consent: Any) -> list[str]:
    if consent == "withdrawn":
        return ["consent_withdrawn"]
    return [] if among(consent, ("granted", "not_required")) else ["consent_unknown"]


def _right_problems(rights: Any, purpose: str, now: int) -> list[str]:
    mine = [x for x in rights if get(x, "purpose") == purpose] if is_list(rights) else []

    def current(right: Any) -> bool:
        expires = utc_ms(right.get("expires_at"))
        return right.get("granted") is True and bool(right.get("reference")) and expires is not None and expires > now

    found = [] if any(map(current, mine)) else [f"right_missing:{purpose}"]
    if any(x.get("granted") is not True for x in mine):
        found.append(f"right_refused:{purpose}")
    return found


def _own_problems(r: Mapping[str, Any], purpose: str, now: int) -> list[str]:
    """Reasons why one record, on its own, may not serve the purpose at this time."""
    author, admitted_by = r.get("author"), r.get("admitted_by")
    checks = (
        (is_digest(r.get("content_digest")), "content_not_pinned"),
        (among(r.get("origin"), ORIGINS) and r.get("split") == "development" and r.get("evaluation_family") is None, "evaluation_lineage_or_unknown_origin"),
        (among(r.get("classification"), ("public", "synthetic")), "not_public_or_synthetic"),
        (r.get("admission") == "admitted" and is_identity(author) and is_identity(admitted_by) and admitted_by != author, "not_independently_admitted"),
        (own(r, "revoked_at") is None, "revoked"),  # a record that does not say is treated as revoked
    )
    return [code for ok, code in checks if not ok] + _consent_problems(r.get("consent")) + _licence_problems(r.get("licence")) + _right_problems(r.get("rights"), purpose, now)


def _ancestry_problems(start: str, by_id: Mapping[str, Mapping[str, Any]], purpose: str, now: int) -> set[str]:
    why: set[str] = set()
    done: set[str] = set()
    stack: list[tuple[str, tuple[str, ...]]] = [(start, ())]
    while stack:
        name, path = stack.pop()
        if name in path:
            why.add("ancestry_cycle")
            continue
        if name in done:
            continue
        done.add(name)
        label = "" if name == start else f"ancestor {name}: "
        record = by_id.get(name)
        if record is None:
            why.add(f"{label}unknown_record")
            continue
        why.update(label + p for p in _own_problems(record, purpose, now))
        parents = record.get("parents")
        if is_list(parents):
            stack += [(parent, (*path, name)) for parent in parents]
        else:
            why.add(f"{label}ancestry_undeclared")
    return why


def trace(records: Sequence[Mapping[str, Any]], candidates: Sequence[str], *, purpose: str, now: Any) -> Json:
    """Checks every candidate and all of its ancestors. Gives the usable ids and, for each refused id, why."""
    at = utc_ms(now)
    if not among(purpose, PURPOSES) or at is None:
        raise TypeError("purpose and time are required")
    by_id = {r["id"]: r for r in records}
    if len(by_id) != len(records):
        raise TypeError("duplicate record id")
    found = {name: _ancestry_problems(name, by_id, purpose, at) for name in in_order(set(candidates))}
    return seal(
        {
            "schema": "dsi.rights-trace/1",
            "purpose": purpose,
            "at": now,
            "usable": [name for name, why in found.items() if not why],
            "refused": {name: in_order(why) for name, why in found.items() if why},
            "records_digest": digest(sorted((dict(r) for r in records), key=lambda r: order(r["id"]))),
        }
    )
