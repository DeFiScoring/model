"""Evaluation material must never be stored as knowledge or served. The evaluation owner has the list. This is the port to it."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ...core.canonical import digest, u16
from ...core.errors import refuse
from ...core.kit import evaluation_path


def _get(value: object, key: str) -> Any:
    # Search asks this many times for each passage, and a plain dict needs no slow check of the abstract type.
    return value.get(key) if type(value) is dict or isinstance(value, Mapping) else None


def excluded(port: Any, record: Any) -> bool:
    """True when the record must not be used. Without a port, or when the port fails, everything is excluded."""
    if _get(record, "eval_holdout") is True or _get(record, "split") == "heldout":
        return True
    if evaluation_path(_get(_get(record, "citation"), "path")) or evaluation_path(_get(record, "member")):
        return True
    ask = getattr(port, "is_excluded", None)
    if not callable(ask):
        return True
    try:
        return ask(record) is not False
    except Exception:
        return True


@dataclass(frozen=True)
class ExclusionList:
    """A port from opaque IDs, digests and family names. It never needs the evaluation content."""

    version: Any
    digest: str
    ids: frozenset[str] = field(repr=False)
    digests: frozenset[str] = field(repr=False)
    families: frozenset[str] = field(repr=False)

    def is_excluded(self, record: Any) -> bool:
        citation = _get(record, "citation")
        ids = [_get(record, k) for k in ("id", "record_id", "candidate_id", "parent_source_id")]
        ids += [_get(citation, "source_id"), *(_get(record, "lineage") or ()), *(_get(record, "original_ids") or ())]
        digests = [_get(record, k) for k in ("digest", "passage_digest")]
        digests += [_get(citation, k) for k in ("object_digest", "text_digest", "span_sha256")]
        return _hit(ids, self.ids) or _hit(digests, self.digests) or _hit([_get(record, "family")], self.families)


def _hit(values: Iterable[Any], known: frozenset[str]) -> bool:
    return any(isinstance(v, str) and v in known for v in values)


def _names(values: Iterable[str] | None) -> frozenset[str]:
    """A single text would count as its letters, and a list of letters excludes nothing."""
    if isinstance(values, str | bytes):
        refuse("exclusion_malformed")
    found = tuple(values or ())
    if not all(isinstance(v, str) for v in found):
        refuse("exclusion_malformed")
    return frozenset(found)


def exclusion_list(*, version: Any, ids: Iterable[str] | None = (), digests: Iterable[str] | None = (), families: Iterable[str] | None = ()) -> ExclusionList:
    lists = {"ids": _names(ids), "digests": _names(digests), "families": _names(families)}
    body = {"version": version, **{name: sorted(values, key=u16) for name, values in lists.items()}}
    return ExclusionList(version=version, digest=digest(body), **lists)
