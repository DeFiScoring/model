"""Read current local sources before rendering a redacted readiness report."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..core.errors import DsiError, fail
from ..core.kit import has_exactly
from ..core.times import iso
from ..datasets.build import check_dataset
from ..datasets.command import summary_from_request
from ..model_registry.command import registry_from
from .gates import BLOCKED, EXPIRED, REVOKED
from .inputs import Json, Summaries


def _corpus_refusal(error: DsiError) -> tuple[str, str]:
    if error.code == "release_revoked" or (error.code == "corpus_not_current" and error.detail in ("revoked", "withdrawn")):
        return REVOKED, "corpus_withdrawn"
    if error.code == "corpus_rights_expired" or (error.code == "corpus_not_current" and error.detail in ("grant_expired", "review_expired")):
        return EXPIRED, "rights_expired"
    return BLOCKED, error.code


def observe(
    summaries: Summaries, sources: Any, *, authority: Json, clock: Callable[[], float], read: Callable[[str], Any], rehearsal: bool,
) -> None:
    """Load operator-selected files and ask the existing registry and dataset verifiers."""
    if summaries.status is not None or summaries.corpora:
        fail("usage", "live_evidence_conflict")
    if (
        not has_exactly(sources, ("registry", "corpora"))
        or not has_exactly(sources["registry"], ("catalogue", "places"))
        or not all(isinstance(p, str) and p for p in sources["registry"].values())
        or not isinstance(sources["corpora"], list)
        or not all(isinstance(p, str) and p for p in sources["corpora"])
    ):
        fail("usage", "readiness_sources_malformed")
    registry = registry_from({**sources["registry"], **authority})
    for model in registry.models():
        registry.verify(model)
    seen: set[str] = set()
    for path in sources["corpora"]:
        request = read(path)
        if not isinstance(request, dict) or not isinstance(request.get("manifest"), str):
            fail("usage", "readiness_sources_malformed")
        manifest = check_dataset(read(request["manifest"]))
        key = f"corpus.{manifest['digest']}"
        if key in seen:
            fail("usage", "two_corpus_sources")
        seen.add(key)
        try:
            # The producer and the report must inspect the same immutable manifest.
            summary = summary_from_request(request, clock, simulated=rehearsal, read=lambda _, snapshot=manifest: snapshot)
        except DsiError as error:
            summaries.corpus_refusals[key] = _corpus_refusal(error)
            continue
        summaries.add(summary)
        if key in summaries.corpora:
            summaries.current_corpora.add(key)
    summaries.add(registry.status(iso(clock())))
    summaries.registry_verified = summaries.status is not None
