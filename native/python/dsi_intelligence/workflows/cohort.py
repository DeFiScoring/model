"""Admission for a private historical workflow cohort using the dataset and release ports."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.canonical import digest, sha256
from ..core.errors import refuse
from ..core.kit import Authenticate, has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import utc_ms
from ..datasets.build import check_dataset
from ..datasets.use import approve_use, recheck_dataset
from ..knowledge.release.exclusion import ExclusionList
from ..knowledge.release.store import ReleaseStore
from .request import MAX_COHORT

Json = dict[str, Any]
SCHEMA = "dsi.workflow-cohort-reference.v1"
REFERENCE = ("schema", "manifest", "context_manifest", "audience", "release", "generation", "notice", "notice_sequence", "chain_evidence")


def check_reference(reference: Any) -> None:
    if (
        not has_exactly(reference, REFERENCE)
        or reference["schema"] != SCHEMA
        or not all(is_digest(reference[k]) for k in ("manifest", "release", "notice", "chain_evidence"))
        or (reference["context_manifest"] is not None and not is_digest(reference["context_manifest"]))
        or not isinstance(reference["audience"], str)
        or not reference["audience"]
        or not all(is_int(reference[k], 1) for k in ("generation", "notice_sequence"))
    ):
        refuse("cohort_reference_malformed")


@dataclass(frozen=True)
class Review:
    """A manifest and the decision independently authenticated for its named purpose."""

    manifest: Json
    decision: Any
    built_by: str


@dataclass(frozen=True)
class HistoricalState:
    """Live Session 05 inputs. Evidence metadata comes from the verified chain port, never the workflow tape."""

    store: ReleaseStore
    materials: Sequence[Json]
    exclusion: ExclusionList
    compute: Review
    chain_evidence: Mapping[str, Json]
    withdrawn: frozenset[str]
    context: Review | None = None


def _times(item: Json, evidence: Json, *, cutoff: int, max_age: int) -> None:
    observed, known, published = (utc_ms(evidence.get(k)) for k in ("observed_at", "known_at", "published_at"))
    if observed is None or known is None or published is None or not observed <= published <= known:
        refuse("cohort_times_unverified")
    if max(observed, known, published) > cutoff:
        refuse("cohort_after_as_of")
    if cutoff - observed > max_age:
        refuse("cohort_stale")
    if observed != utc_ms(item["event_at"]) or known != utc_ms(item["known_at"]):
        refuse("cohort_observation_changed")


def _calls(data: bytes, request: Json, items: Mapping[str, Json], materials: Mapping[str, Json], chain: Mapping[str, Json]) -> None:
    supplied = parse(data)
    if not isinstance(supplied, dict) or not isinstance(supplied.get("calls"), list) or not supplied["calls"]:
        refuse("cohort_incomplete")
    # Private evidence cannot be introduced through caller-supplied retrieval metadata.
    if supplied.get("about") != {}:
        refuse("cohort_context_metadata_unverified")
    cutoff = utc_ms(request["as_of"]) or 0
    age = request["input"]["max_age_seconds"] * 1000
    subject = request["subject"]
    if not all(isinstance(subject[k], str) and subject[k].strip() for k in ("protocol", "deployment", "version")):
        refuse("cohort_deployment_unpinned")
    used: set[str] = set()
    for call in supplied["calls"]:
        if not isinstance(call, dict) or not isinstance(call.get("inputs"), dict) or not isinstance(call.get("evidence"), list) or not call["evidence"]:
            refuse("cohort_incomplete")
        pinned = {}
        for ref in call["evidence"]:
            if not isinstance(ref, dict) or not isinstance(ref.get("id"), str):
                refuse("cohort_incomplete")
            id = ref["id"]
            item, material, verified = items.get(id), materials.get(id), chain.get(id)
            if item is None or material is None or verified is None or item["kind"] != "observation":
                refuse("cohort_incomplete")
            _times(item, verified, cutoff=cutoff, max_age=age)
            scope = item["scope"]
            if (
                verified.get("chain_id") != scope["network"]
                or scope["network"] not in subject["chain_ids"]
                or call.get("chain_id") != scope["network"]
            ):
                refuse("cohort_wrong_chain")
            if any(scope[k] != subject[k] for k in ("protocol", "deployment", "version")):
                refuse("cohort_wrong_deployment")
            if verified.get("finality") != "final" or verified.get("block") is None or verified.get("basis") != "observed":
                refuse("cohort_unfinalized")
            as_given = {k: v for k, v in verified.items() if k != "published_at"}
            if digest(ref) != digest(as_given) or ref.get("digest") != item["digest"]:
                refuse("cohort_evidence_changed")
            values = material["values"]["values"]
            if digest(values) != item["digest"]:
                refuse("cohort_evidence_changed")
            for key, value in values.items():
                if value is None or pinned.setdefault(key, value) != value:
                    refuse("cohort_incomplete")
            used.add(id)
        if digest(pinned) != digest(call["inputs"]):
            refuse("cohort_inputs_changed")
    if used != items.keys():
        refuse("cohort_incomplete")


class HistoricalCohorts:
    """Resolves and rechecks an exact dataset against the authoritative current sources."""

    def __init__(self, *, current: Callable[[str], HistoricalState], authenticate: Authenticate, now: Callable[[], str]) -> None:
        self.current, self.authenticate, self.now = current, authenticate, now

    def _permit(
        self, review: Review, state: HistoricalState, *, purpose: str, expected: str, at: str, audience: str, as_of: str, release: Json
    ) -> tuple[Json, Json]:
        manifest = check_dataset(review.manifest)
        if (
            manifest["digest"] != expected
            or manifest["purpose"] != purpose
            or manifest["grant_purpose"] != "research"
            or manifest["audience"] != audience
            or utc_ms(manifest["as_of"]) != utc_ms(as_of)
            or manifest["release"] != release
            or manifest["exclusion"] != state.exclusion.digest
        ):
            refuse("cohort_manifest_mismatch")
        checked = recheck_dataset(manifest, state.materials, at=at, exclusion=state.exclusion, withdrawn=state.withdrawn | set(state.store.revoked()))
        if not checked["usable"]:
            why = next((p["reason"] for p in checked["problems"]), "incomplete")
            refuse(f"cohort_{why}")
        if any(m["corrected_at"] is not None for m in manifest["items"]):
            refuse("cohort_corrected")
        # A newly recorded correction known by the historical cutoff also invalidates a previously built manifest.
        cut = utc_ms(as_of) or 0
        ids = {x["id"] for x in manifest["items"]}
        if any(m.get("correction_of") in ids and (utc_ms(m.get("known_at")) or cut + 1) <= cut for m in state.materials):
            refuse("cohort_corrected")
        permit = approve_use(manifest, checked, review.decision, at=at, built_by=review.built_by, authenticate=self.authenticate)
        if permit.get("authenticated") is not True:
            refuse("cohort_authority_required")
        return manifest, permit

    def resolve(self, request: Json, data: bytes, *, model: bool) -> Json:
        ref = request["input"].get("reference")
        check_reference(ref)
        if len(data) > MAX_COHORT:
            refuse("cohort_too_large")
        if request["input"]["sha256"] != sha256(data):
            refuse("cohort_changed")
        at = self.now()
        started = utc_ms(at)
        if started is None:
            refuse("cohort_clock_invalid")
        try:
            state = self.current(at)
            if not isinstance(state, HistoricalState):
                refuse("cohort_state_unavailable")
            view = state.store.view(use="indexing", purpose="research", audience=ref["audience"])
        except (OSError, ValueError):
            refuse("cohort_state_unavailable")
        live, notice = view["release"], view["notice"]
        if live["generation"] < ref["generation"] or notice["sequence"] < ref["notice_sequence"]:
            refuse("cohort_generation_rollback")
        if (live["generation"], live["manifest_sha256"], notice["sequence"], notice["sha256"]) != (
            ref["generation"],
            ref["release"],
            ref["notice_sequence"],
            ref["notice"],
        ):
            refuse("cohort_release_changed")
        release = {k: live[k] for k in ("channel", "generation", "manifest_sha256")}
        args = {"at": at, "audience": ref["audience"], "as_of": request["as_of"], "release": release}
        manifest, computation = self._permit(state.compute, state, purpose="research", expected=ref["manifest"], **args)
        items = {m["id"]: m for m in manifest["items"]}
        materials = {m["id"]: m for m in state.materials}
        if len(materials) != len(state.materials):
            refuse("cohort_duplicate_material")
        _calls(data, request, items, materials, state.chain_evidence)
        chain_evidence = digest({id: state.chain_evidence[id] for id in items})
        if chain_evidence != ref["chain_evidence"]:
            refuse("cohort_evidence_changed")
        context = None
        if model:
            if state.context is None or ref["context_manifest"] is None:
                refuse("cohort_model_context_not_approved")
            context_manifest, context = self._permit(state.context, state, purpose="retrieval", expected=ref["context_manifest"], **args)
            granted = {m["id"]: m["digest"] for m in context_manifest["items"]}
            if granted != {k: v["digest"] for k, v in items.items()}:
                refuse("cohort_model_context_mismatch")
        # A release or notice can change while the provider checks the decision.
        current_notice = state.store.notice_state()
        mark = {k: live[k] for k in ("generation", "manifest_sha256")}
        standing = state.store.status()
        if standing["active"] != mark or standing["notice"] != notice or current_notice["sequence"] != notice["sequence"]:
            refuse("cohort_release_changed")
        if standing["high"] != mark:
            refuse("cohort_generation_rollback")
        ended = utc_ms(self.now())
        if ended is None or ended < started:
            refuse("cohort_clock_invalid")
        expiry = [live["expires_at"], current_notice["expires_at"], computation["expires_at"]]
        if context is not None:
            expiry.append(context["expires_at"])
        for id in items:
            expiry.append(materials[id]["grant"]["expires_at"])
            if materials[id]["review_expires_at"] is not None:
                expiry.append(materials[id]["review_expires_at"])
        if any((utc_ms(value) or 0) <= ended for value in expiry):
            refuse("cohort_rights_expired")
        return {
            "dataset": manifest["digest"],
            "chain_evidence": chain_evidence,
            "release": release,
            "revocation": notice,
            "compute_permit": computation["decision_digest"],
            "context_permit": context["decision_digest"] if context else None,
            "inputs": len(items),
        }
