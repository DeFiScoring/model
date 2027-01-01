"""What a person recorded about a source, and rows of observed values. Both are data that somebody claims, and neither grants a use.

Three times are kept apart. event_at: when it happened. known_at: when anyone could first know it. fetched_at: when we got it.
Only known_at decides what a question about the past may see.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..core.canonical import digest, u16len
from ..core.errors import DsiError, refuse
from ..core.jsre import js
from ..core.kit import SOURCE_KEY, has_exactly, is_digest, secret_kind, trim
from ..core.times import utc_ms

FACTS_SCHEMA, OBSERVATION_SCHEMA = "dsi.source-facts.v1", "dsi.observation.v1"
HISTORICAL_OBSERVATION_SCHEMA = "dsi.observation.v2"
SCOPE = ("network", "protocol", "deployment", "version", "market")
#: The specialists of the portfolio (#209) that a source can serve.
ROLES = ("protocol", "blockchain", "oracle", "contract-security", "governance", "incident", "quantitative-risk", "engineering", "method")
_FACTS = (
    "schema", "record_id", "passage_digest", "event_at", "published_at", "known_at", "fetched_at", "unknown", "role", "entity", "scope", "correction_of",
    "group",
)
_ROW = ("schema", "id", "entity", "event_at", "known_at", "fetched_at", "values", "missing", "source_id", "source_digest", "correction_of", "group", "scope")
_HISTORICAL_ROW = (*_ROW, "published_at", "revision", "block")
_BLOCK = ("number", "hash", "finality", "finality_at")
_OBSERVATION_ID = js(r"^obs\.[0-9a-f]{40}$")
_BLOCK_NUMBER = js(r"^(0|[1-9][0-9]{0,19})$")
_BLOCK_HASH = js(r"^0x[0-9a-f]{64}$")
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


def check_historical(r: Mapping[str, Any], code: str) -> None:
    scope = r["scope"]
    _check_scope(scope, code)
    if scope["network"] is None or (
        scope["protocol"] is not None and (scope["deployment"] is None or scope["version"] is None)
    ):
        refuse(code, "historical scope")
    _check_times(r, _TIMES, code)
    event, published, known, fetched = (utc_ms(r[k]) for k in _TIMES)
    if event is None or published is None or known is None or fetched is None or event > published:
        refuse(code, "historical times")
    if not _text(r["revision"]):
        refuse(code, "source revision")
    block = r["block"]
    if (
        not has_exactly(block, _BLOCK) or not _named(_BLOCK_NUMBER, block["number"])
        or int(block["number"]) >= 2**64 or not _named(_BLOCK_HASH, block["hash"])
        or block["finality"] not in ("observed", "safe", "finalized", "reorged")
    ):
        refuse(code, "block")
    finality_at = utc_ms(block["finality_at"])
    if finality_at is None or not event <= finality_at <= known:
        refuse(code, "finality time")
    if r["correction_of"] is not None and not _named(_OBSERVATION_ID, r["correction_of"]):
        refuse(code, "historical correction")


def observation_id(row: Mapping[str, Any]) -> str:
    """The ID follows from the content, so a changed value cannot keep its ID."""
    fields = _HISTORICAL_ROW if row["schema"] == HISTORICAL_OBSERVATION_SCHEMA else _ROW
    return f"obs.{digest({k: row[k] for k in fields if k != 'id'})[:40]}"


def check_observation(r: Any) -> dict[str, Any]:
    """One row. Values are exact text, because a number of a chain does not fit into a double."""
    code = "observation_malformed"
    if not isinstance(r, dict) or r.get("schema") not in (OBSERVATION_SCHEMA, HISTORICAL_OBSERVATION_SCHEMA):
        refuse(code, "schema")
    historical = r["schema"] == HISTORICAL_OBSERVATION_SCHEMA
    if not has_exactly(r, _HISTORICAL_ROW if historical else _ROW) or not _text(r["entity"]) or not _optional(r["group"]):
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
    if historical:
        check_historical(r, code)
    if r["id"] != observation_id(r):
        refuse(code, "the ID does not belong to this content")
    return r


def observation_matches(item: Mapping[str, Any], body: Any, *, group: Any) -> bool:
    """Reconstruct the original observation, using metadata from the manifest and values from the payload."""
    if not has_exactly(body, ("values", "missing")) or not isinstance(body["values"], dict):
        return False
    historical = "block" in item
    fields = _HISTORICAL_ROW if historical else _ROW
    row = {key: item[key] for key in fields if key not in ("schema", "group", "values", "missing")}
    row.update(body, schema=HISTORICAL_OBSERVATION_SCHEMA if historical else OBSERVATION_SCHEMA, group=group)
    try:
        check_observation(row)
    except DsiError:
        return False
    return digest(body["values"]) == item["digest"]
