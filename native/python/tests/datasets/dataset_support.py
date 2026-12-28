"""Synthetic materials for dataset tests. Names, sources and values are invented."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from knowledge.knowledge_support import NONE, grant_for, key

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.datasets.build import build_dataset
from dsi_intelligence.datasets.facts import FACTS_SCHEMA, OBSERVATION_SCHEMA, SCOPE, observation_id

Record = dict[str, Any]
_LETTERS = str.maketrans("0123456789", "ghijklmnop")
AT = "2026-06-01T00:00:00Z"
SHARES = {"method": "group", "salt": "s1", "shares": {"train": 8, "dev": 2}}
CUTS = {"method": "time", "embargo_days": 0, "cuts": [{"split": "train", "until": "2026-03-01T00:00:00Z"}, {"split": "dev", "until": None}]}
ALL = {"storage": True, "indexing": True, "rag": True, "embedding": True, "training": True, "redistribution": False}


def scope(**over: Any) -> Record:
    return {**dict.fromkeys(SCOPE), **over}


def grant(source: str, **over: Any) -> Record:
    given = {"rights": ALL, "purposes": ["engineering", "evaluation", "research", "training"], **over}
    return grant_for(key(source), **given)


def passage(name: str, text: str | None = None, **over: Any) -> Record:
    """A released passage in the common form. `source` names its document, and by default every passage has its own."""
    source = over.pop("source", name)
    # Words of letters only: the search for copies reads every number as the same word.
    text = text or " ".join(sha256(f"{name}.{n}").translate(_LETTERS)[:8] for n in range(12))
    return {
        "id": f"doc.{name}", "kind": "passage", "digest": sha256(text), "text": text, "values": None, "facts": "given", "source_id": key(source),
        "source_digest": sha256(source), "revision": "rev_1", "lineage": [key(source)], "depends_on": [], "original_ids": [], "family": None,
        "access_class": "programme-internal", "grant": grant(source), "state": "reviewed", "decision_checked": True, "supersedes": [], "claim": None,
        "stance": None, "valid_from": None, "review_expires_at": "2026-12-01T00:00:00Z", "event_at": None, "published_at": None,
        "known_at": "2026-01-10T00:00:00Z", "fetched_at": "2026-01-11T00:00:00Z", "role": "protocol", "entity": None, "scope": scope(),
        "correction_of": None, "group": None, **over,
    }


def row(value: str | None, known: str, *, event: str = "2026-01-05T00:00:00Z", source: str = "feed", **over: Any) -> Record:
    r = {
        "schema": OBSERVATION_SCHEMA, "entity": "market-1", "event_at": event, "known_at": known, "fetched_at": "2026-05-30T00:00:00Z",
        "values": {"price": value}, "missing": {} if value else {"price": "feed was down"}, "source_id": key(source), "source_digest": sha256(source),
        "correction_of": None, "group": None, "scope": scope(network="net-1"), **over,
    }
    return {**r, "id": observation_id(r)}


def facts(view_passage: Mapping[str, Any], **over: Any) -> Record:
    return {
        "schema": FACTS_SCHEMA, "record_id": view_passage["id"], "passage_digest": view_passage["digest"], "event_at": None, "published_at": None,
        "known_at": "2026-01-10T00:00:00Z", "fetched_at": "2026-01-11T00:00:00Z", "unknown": {"event_at": "no event", "published_at": "not stated"},
        "role": "protocol", "entity": None, "scope": scope(), "correction_of": None, "group": None, **over,
    }


def build(materials: Sequence[Record], **over: Any) -> dict[str, Record]:
    given: Record = {
        "name": "sample", "version": 1, "purpose": "retrieval", "audience": "programme", "as_of": AT, "at": AT, "exclusion": NONE, "release": None,
        "withdrawn": [], "split": {"method": "none"}, **over,
    }
    if given["purpose"] in ("retrieval", "embedding"):
        given.setdefault("grant_purpose", "engineering")
    return build_dataset(materials, **given)


def ids(built: Mapping[str, Any]) -> list[str]:
    return [x["id"].removeprefix("doc.") for x in built["manifest"]["items"]]


def left(built: Mapping[str, Any]) -> dict[str, str]:
    return {x["id"].removeprefix("doc."): x["reason"] for x in built["report"]["left_out"]}


def splits(built: Mapping[str, Any]) -> dict[str, str]:
    return {x["id"].removeprefix("doc."): x["split"] for x in built["manifest"]["items"]}
