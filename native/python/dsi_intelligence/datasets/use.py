"""What has to hold before a dataset is used, and what happens to it when something is withdrawn.

A manifest is an inventory. It says nothing about approval, and a manifest that was right yesterday can be wrong today.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from ..core.canonical import digest, sha256, u16
from ..core.contracts import decision_allows
from ..core.errors import refuse
from ..core.jsre import js
from ..core.kit import Authenticate, decision_from, has_exactly, is_digest, same_identity
from ..core.times import utc_ms
from .build import HISTORICAL_SCHEMA, Record, check_dataset, descendants, excluded_materials, known_corrections, marks_of, partition_changes, right_problem
from .facts import observation_matches

DERIVED_SCHEMA = "dsi.derived-artifact.v1"
#: What happens to a thing that was made from a dataset when one of its items is withdrawn. A model or an index cannot forget one
#: item, so the whole of it goes. A result stays as history and must not support anything new.
ON_WITHDRAWAL: Mapping[str, str] = MappingProxyType({
    "embedding-index": "purge", "feature-table": "purge", "adapter": "purge", "reranker": "purge", "snapshot": "purge", "evaluation-result": "stale",
    "threshold": "stale", "report": "stale",
})
_ID = js(r"^[a-z][a-z0-9_.:-]{2,127}$")
#: Fields that a use relies on. A new grant for the same text is no change, because the right itself is checked again.
_RELIED_ON = (
    "kind", "digest", "source_id", "source_digest", "revision", "lineage", "family", "access_class", "state", "decision_checked",
    "role", "entity", "scope", "known_at", "event_at", "published_at", "fetched_at", "correction_of", "claim", "stance",
)


# Before each use


def recheck_dataset(manifest: Any, materials: Iterable[Record], *, at: str, exclusion: Any, withdrawn: Iterable[str]) -> Record:
    """Compares a manifest with what the stores say now. {"usable", "problems": [{id, reason}]}.

    One bad item makes the whole dataset unusable, because its counts, groups and digest were made with that item. Build the next version.
    """
    m, now = check_dataset(manifest), utc_ms(at)
    if now is None or isinstance(withdrawn, str | bytes):
        refuse("dataset_input", "at or withdrawn")
    if now < utc_ms(m["rights_checked_at"]):
        refuse("dataset_input", "recheck precedes the manifest")
    cutoff = utc_ms(m["as_of"])
    materials = list(materials)
    have = {x["id"]: x for x in materials}
    if len(have) != len(materials):
        refuse("duplicate_id")
    gone = descendants(materials, set(withdrawn))
    tainted = excluded_materials(materials, exclusion)
    corrected = known_corrections(materials, cutoff) if m["purpose"] != "research" else {}
    included = {item["id"] for item in m["items"]}
    problems = []
    for item in m["items"]:
        x = have.get(item["id"])
        if x is None:
            why: str | None = "no_longer_available"
        elif x["id"] in tainted:
            why = "evaluation_material"
        elif x["id"] in gone:
            why = "withdrawn"
        elif (
            m["split"]["method"] != "none" and x["kind"] == "passage"
            and (not isinstance(x["text"], str) or sha256(x["text"]) != x["digest"])
        ):
            why = "changed"
        elif any(digest(x[k]) != digest(item[k]) for k in _RELIED_ON):
            why = "changed"
        elif x["kind"] == "observation" and (
            x.get("block") != item.get("block")
            or ("block" in item and x["group"] != item["observation_group"])
            or not observation_matches(x, x["values"], group=x["group"])
        ):
            why = "changed"
        elif item["id"] in corrected:
            why = "corrected"
        elif x["valid_from"] is not None and ((valid := utc_ms(x["valid_from"])) is None or valid > cutoff):
            why = "not_yet_known"
        elif any(parent not in included for parent in x["depends_on"]):
            why = "dependency_unavailable"
        elif x["review_expires_at"] is not None and (utc_ms(x["review_expires_at"]) or 0) <= now:
            why = "review_expired"
        else:
            why = right_problem(x["grant"], x["lineage"], purpose=m["purpose"], grant_purpose=m["grant_purpose"], audience=m["audience"], at=now)
        if why:
            problems.append({"id": item["id"], "reason": why})
    if not problems:
        if m["exclusion"] != getattr(exclusion, "digest", None):
            problems.append({"id": None, "reason": "exclusion_changed"})
        else:
            changed = partition_changes(m, [have[item["id"]] for item in m["items"]])
            problems.extend({"id": item["id"], "reason": "split_changed"} for item in m["items"] if item["id"] in changed)
    return {"schema": "dsi.dataset-recheck.v1", "manifest_digest": m["digest"], "at": at, "usable": not problems and bool(m["items"]), "problems": problems}


def use_subject(manifest: Any) -> Record:
    """What a person approves: this manifest for this purpose and audience. Any other item, right or split needs a new decision."""
    m = check_dataset(manifest)
    return {
        "schema": "dsi.dataset-use-subject.v1", **{k: m[k] for k in ("name", "version", "purpose", "grant_purpose", "audience", "as_of")},
        "manifest_digest": m["digest"], "items": len(m["items"]),
    }


def approve_use(
    manifest: Any, recheck: Any, decision: Any, *, at: str, built_by: str, authenticate: Authenticate | None = None, simulated: bool = False,
) -> Record:
    """A version 1 simulation permit. Signed research use goes through DatasetDecisions.

    built_by: who made the manifest. The same person cannot approve it. recheck: from recheck_dataset(), at the same time.
    """
    subject = use_subject(manifest)
    require_recheck(recheck, subject["manifest_digest"], at)
    if simulated is not True:
        refuse("authentication_required")
    if manifest["schema"] == HISTORICAL_SCHEMA and manifest["release"] is not None:
        refuse("historical_release_unverified")
    decision = decision_from(authenticate, decision, {"purpose": "dataset_use", "subject": subject, "at": at})
    allowed, reason = decision_allows(decision, kind="human-approval", subject_kind="evidence", subject=subject, at=at)
    if not allowed:
        refuse("use_not_approved", reason)
    if same_identity(decision["decided_by"]["id"], built_by):
        refuse("self_review", "the dataset")
    return {
        "schema": "dsi.dataset-permit.v1", "subject": subject, "decision_digest": digest(decision), "expires_at": decision["expires_at"],
        "authenticated": False,
    }


def require_recheck(recheck: Any, manifest_digest: str, at: str) -> None:
    if not isinstance(recheck, Mapping) or recheck.get("manifest_digest") != manifest_digest or recheck.get("at") != at:
        refuse("recheck_missing", "for this manifest and this time")
    if recheck.get("usable") is not True:
        refuse("dataset_not_usable")


# After a withdrawal


def check_derived(d: Any) -> Record:
    """{"schema", "id", "kind", "datasets": [manifest digest], "parents": [ID of another artifact]}."""
    if (
        not has_exactly(d, ("schema", "id", "kind", "datasets", "parents")) or d["schema"] != DERIVED_SCHEMA or d["kind"] not in ON_WITHDRAWAL
        or not isinstance(d["id"], str) or _ID.search(d["id"]) is None or not isinstance(d["datasets"], list) or not isinstance(d["parents"], list)
        or not all(is_digest(x) for x in d["datasets"]) or not all(isinstance(x, str) for x in d["parents"]) or not (d["datasets"] or d["parents"])
    ):
        refuse("derived_malformed")
    return d


def dataset_impact(manifests: Sequence[Any], derived: Sequence[Any], withdrawn: Iterable[str], materials: Sequence[Record] = ()) -> Record:
    """Which datasets and which things made from them end when these records or sources are withdrawn.

    A later version of a dataset does not save an artifact that was made from an earlier one. materials: when they are given, a
    record that only depends on a withdrawn one is found too. A dataset or parent that is not listed is reported as unknown,
    and its artifact counts as affected, because nobody can show that it is clean.
    """
    if isinstance(withdrawn, str | bytes):
        refuse("dataset_input", "withdrawn")
    gone = set(withdrawn)
    gone |= descendants(materials, gone)
    datasets, dead = [], set()
    known = {check_dataset(m)["digest"]: m for m in manifests}
    for m in manifests:
        hit = [x["id"] for x in m["items"] if not gone.isdisjoint((x["id"], x["source_id"], *x["lineage"]))]
        if hit:
            dead.add(m["digest"])
            datasets.append({"manifest_digest": m["digest"], "name": m["name"], "version": m["version"], "purpose": m["purpose"], "items": hit})
    arts = {check_derived(d)["id"]: d for d in derived}
    if len(arts) != len(derived):
        refuse("duplicate_id", "derived")
    unknown = {x for d in derived for x in (*(s for s in d["datasets"] if s not in known), *(p for p in d["parents"] if p not in arts))}
    ended: set[str] = set()
    changed = True
    while changed:
        changed = False
        for i, d in arts.items():
            if i not in ended and any(x in dead or x in unknown or x in ended for x in (*d["datasets"], *d["parents"])):
                ended.add(i)
                changed = True
    return {
        "schema": "dsi.dataset-impact.v1", "withdrawn": sorted(set(withdrawn), key=u16), "datasets": datasets,
        "artifacts": [{"id": i, "kind": arts[i]["kind"], "action": ON_WITHDRAWAL[arts[i]["kind"]]} for i in sorted(ended, key=u16)],
        "unknown": sorted(unknown, key=u16),
    }


# Two datasets


def overlap(a: Any, b: Any) -> Record:
    """What two manifests share: records, texts, sources with their ancestors, families and claims.

    It compares labels and digests. Two texts that are only nearly the same are found by build_dataset(separate_from=), which has the texts.
    """
    a, b = check_dataset(a), check_dataset(b)
    both = marks_of(a["items"]) & marks_of(b["items"])
    kinds = sorted({k for k, _ in both})
    return {
        "schema": "dsi.dataset-overlap.v1", "of": [a["digest"], b["digest"]], "separate": not both, "shared": {k: sum(x == k for x, _ in both) for k in kinds},
        "items": [sorted((x["id"] for x in m["items"] if marks_of([x]) & both), key=u16) for m in (a, b)], "near_duplicates": "not_compared",
    }
