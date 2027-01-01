"""Validate the aggregate envelope from the dataset summary producer."""

from __future__ import annotations

from typing import Any

from ..core.canonical import MAX_SAFE, digest
from ..core.kit import has_exactly, is_digest, is_int
from ..core.times import utc_ms
from ..datasets.build import PURPOSES
from ..datasets.summary import PRODUCER, SCHEMA

_FIELDS = (
    "schema",
    "producer",
    "id",
    "digest",
    "synthetic",
    "items",
    "purpose",
    "grant_purpose",
    "audience",
    "as_of",
    "rights_checked_at",
    "rights_expire_at",
    "withdrawn",
    "permit",
    "authority",
    "release",
    "notice",
    "exclusion",
    "separate_from",
    "provenance",
    "conflicting_claims",
    "excluded",
    "evidence_digest",
)


def problem(value: dict[str, Any]) -> str | None:
    if not has_exactly(value, _FIELDS):
        return "wrong_form"
    if not all(is_digest(value[k]) for k in ("digest", "permit", "exclusion", "evidence_digest")):
        return "wrong_form"
    purpose = value["purpose"]
    if (
        value["producer"] != PRODUCER
        or value["id"] != f"corpus.{value['digest']}"
        or not isinstance(purpose, str)
        or purpose not in PURPOSES
        or not all(isinstance(value[k], str) and 0 < len(value[k]) <= 128 for k in ("audience", "grant_purpose"))
        or (PURPOSES[purpose][1] is not None and value["grant_purpose"] != PURPOSES[purpose][1])
        or not isinstance(value["synthetic"], bool)
        or not isinstance(value["withdrawn"], bool)
        or value["authority"] not in ("authenticated", "simulated")
        or (value["authority"] == "simulated" and not value["synthetic"])
    ):
        return "wrong_form"
    release, notice, provenance = (value[k] for k in ("release", "notice", "provenance"))
    if (
        not has_exactly(release, ("generation", "manifest_sha256"))
        or not is_int(release["generation"], 1)
        or not is_digest(release["manifest_sha256"])
        or not has_exactly(notice, ("sequence", "sha256"))
        or not is_int(notice["sequence"], 1)
        or not is_digest(notice["sha256"])
        or not has_exactly(provenance, ("digest", "sources"))
        or not is_digest(provenance["digest"])
        or not is_int(value["items"], 1)
        or not is_int(provenance["sources"], 1)
        or provenance["sources"] > value["items"]
        or not is_int(value["conflicting_claims"], 0)
        or value["conflicting_claims"] > value["items"]
    ):
        return "wrong_form"
    excluded, separate = value["excluded"], value["separate_from"]
    if not isinstance(excluded, dict) or not all(is_int(count, 1) for count in excluded.values()) or sum(excluded.values()) > MAX_SAFE:
        return "wrong_form"
    if not isinstance(separate, list) or not all(is_digest(item) for item in separate):
        return "wrong_form"
    cutoff, checked, ends = (utc_ms(value[k]) for k in ("as_of", "rights_checked_at", "rights_expire_at"))
    if cutoff is None or checked is None or ends is None or not cutoff <= checked < ends:
        return "impossible_date"
    expected = digest({k: v for k, v in value.items() if k != "evidence_digest"})
    return None if value["evidence_digest"] == expected else "seal_broken"


def source_evidence(corpus: dict[str, Any], *, current: bool) -> dict[str, Any]:
    """Keep provenance evidence and counts without exposing source records or permit scope labels."""
    if corpus["schema"] != SCHEMA:
        return {"source": "historical", "current": False}
    return {
        "source": "dataset_summary",
        "current": current,
        **{key: corpus[key] for key in ("evidence_digest", "release", "notice", "exclusion", "provenance", "rights_checked_at")},
        "excluded_items": sum(corpus["excluded"].values()),
        "separate_datasets": len(corpus["separate_from"]),
    }


def rights_identity(corpus: dict[str, Any] | None) -> str | None:
    if corpus is None:
        return None
    if corpus["schema"] != SCHEMA:
        return digest({key: value for key, value in corpus.items() if key != "rights_checked_at"})
    fields = (
        "digest",
        "purpose",
        "grant_purpose",
        "audience",
        "as_of",
        "rights_expire_at",
        "withdrawn",
        "permit",
        "authority",
        "release",
        "notice",
        "exclusion",
        "separate_from",
        "provenance",
        "synthetic",
    )
    return digest({key: corpus[key] for key in fields})
