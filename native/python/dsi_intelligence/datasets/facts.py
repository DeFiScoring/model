"""What a person recorded about a source, and rows of observed values. Both are data that somebody claims, and neither grants a use.

Three times are kept apart. event_at: when it happened. known_at: when anyone could first know it. fetched_at: when we got it.
Only known_at decides what a question about the past may see.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..core.canonical import digest, u16len
from ..core.errors import refuse
from ..core.jsre import js
from ..core.kit import SOURCE_KEY, has_exactly, is_digest, secret_kind, trim
from ..core.times import utc_ms

FACTS_SCHEMA, OBSERVATION_SCHEMA = "dsi.source-facts.v1", "dsi.observation.v1"
SCOPE = ("network", "protocol", "deployment", "version", "market")
#: The specialists of the portfolio (#209) that a source can serve.
ROLES = ("protocol", "blockchain", "oracle", "contract-security", "governance", "incident", "quantitative-risk", "engineering", "method")
_FACTS = (
    "schema", "record_id", "passage_digest", "event_at", "published_at", "known_at", "fetched_at", "unknown", "role", "entity", "scope", "correction_of",
    "group",
)
_ROW = ("schema", "id", "entity", "event_at", "known_at", "fetched_at", "values", "missing", "source_id", "source_digest", "correction_of", "group", "scope")
_TIMES = ("event_at", "published_at", "known_at", "fetched_at")
_ID, _NAME = js(r"^[a-z][a-z0-9_.:-]{2,127}$"), js(r"^[a-z][a-z0-9_]{0,63}$")


def _text(x: object, most: int = 200) -> bool:
    return isinstance(x, str) and trim(x) != "" and u16len(x) <= most


def _optional(x: object) -> bool:
    return x is None or _text(x)


def _named(pattern: Any, x: object) -> bool:
    return isinstance(x, str) and pattern.search(x) is not None


def _reasons(x: object, names: set[str]) -> bool:
    return isinstance(x, dict) and set(x) == names and all(_text(r) for r in x.values())


def _check_scope(scope: object, code: str) -> None:
    if not has_exactly(scope, SCOPE) or not all(_optional(v) for v in scope.values()):  # type: ignore[attr-defined]
        refuse(code, "scope")
    # An address or a version without its network could be one of many.
    if scope["network"] is None and any(scope[k] is not None for k in ("deployment", "market")):  # type: ignore[index]
        refuse(code, "a deployment needs its network")


def _check_times(x: Mapping[str, Any], names: tuple[str, ...], code: str) -> None:
    ms = {n: utc_ms(x[n]) for n in names if x[n] is not None}
    if None in ms.values():
        refuse(code, "times")
    # Nobody knows a source before it is published, and nobody has it before it can be known.
    for early, late in (("published_at", "known_at"), ("known_at", "fetched_at")):
        if early in ms and late in ms and ms[early] > ms[late]:  # type: ignore[operator]
            refuse(code, f"{early} is after {late}")


def check_facts(f: Any) -> dict[str, Any]:
    """A time that nobody knows is null, and `unknown` says why. It is never filled in with another time."""
    code = "facts_malformed"
    if not has_exactly(f, _FACTS) or f["schema"] != FACTS_SCHEMA or not _named(_ID, f["record_id"]) or not is_digest(f["passage_digest"]):
        refuse(code, "fields")
    _check_times(f, _TIMES, code)
    if not _reasons(f["unknown"], {n for n in _TIMES if f[n] is None}):
        refuse(code, "every unknown time needs its reason")
    if f["role"] not in ROLES or not _optional(f["entity"]) or not _optional(f["group"]):
        refuse(code, "labels")
    if f["correction_of"] is not None and (not _named(_ID, f["correction_of"]) or f["correction_of"] == f["record_id"]):
        refuse(code, "correction_of")
    _check_scope(f["scope"], code)
    return f


def observation_id(row: Mapping[str, Any]) -> str:
    """The ID follows from the content, so a changed value cannot keep its ID."""
    return f"obs.{digest({k: row[k] for k in _ROW if k != 'id'})[:40]}"


def check_observation(r: Any) -> dict[str, Any]:
    """One row. Values are exact text, because a number of a chain does not fit into a double."""
    code = "observation_malformed"
    if not has_exactly(r, _ROW) or r["schema"] != OBSERVATION_SCHEMA or not _text(r["entity"]) or not _optional(r["group"]):
        refuse(code, "fields")
    if not _named(SOURCE_KEY, r["source_id"]) or not is_digest(r["source_digest"]):
        refuse(code, "source")
    _check_times(r, ("event_at", "known_at", "fetched_at"), code)
    if any(r[n] is None for n in ("event_at", "known_at", "fetched_at")):
        refuse(code, "a row without its times cannot be used at any time")
    values = r["values"]
    if not isinstance(values, dict) or not values or not all(_named(_NAME, k) and (v is None or _text(v, 400)) for k, v in values.items()):
        refuse(code, "values are exact text or null")
    if any(secret_kind(v) for v in values.values() if v):
        refuse("secret_like_value")
    if not _reasons(r["missing"], {k for k, v in values.items() if v is None}):
        refuse(code, "every missing value needs its reason")
    _check_scope(r["scope"], code)
    if r["correction_of"] is not None and not _named(_ID, r["correction_of"]):
        refuse(code, "correction_of")
    if r["id"] != observation_id(r):
        refuse(code, "the ID does not belong to this content")
    return r
