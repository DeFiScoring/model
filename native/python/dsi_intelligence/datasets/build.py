"""Builds one dataset manifest from materials: an inventory of what may be used for one purpose, as it was known at one time.

    materials -> rights and withdrawals -> what was known then -> groups that belong together -> splits -> manifest

The manifest holds IDs, digests, times and labels, and no text and no value. It approves nothing: use.py asks for the decision of
a person. What became known after as_of is not mentioned in it at all. Only the separate report for the operator counts it.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict, deque
from collections.abc import Collection, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from ..core.canonical import digest, sha256, u16
from ..core.errors import refuse
from ..core.jsre import js
from ..core.kit import has_exactly, is_digest, is_int
from ..core.times import utc_ms
from ..knowledge.release.record import check_grant, grant_allows
from .facts import check_facts, check_historical
from .materials import material_excluded
from .near import LIMIT, near_duplicates

Record = dict[str, Any]
SCHEMA = "dsi.dataset-manifest.v1"
HISTORICAL_SCHEMA = "dsi.dataset-manifest.v2"
#: The rights that a purpose needs, and the purpose that the grant has to name. With None the caller names the working purpose.
#: A right for one purpose is never read as a right for another one.
PURPOSES: Mapping[str, tuple[tuple[str, ...], str | None]] = MappingProxyType({
    "retrieval": (("storage", "indexing", "rag"), None), "embedding": (("storage", "indexing", "embedding"), None),
    "evaluation": (("storage", "indexing"), "evaluation"), "research": (("storage", "indexing"), "research"), "training": (("storage", "training"), "training"),
})
_NAME = js(r"^[a-z][a-z0-9_-]{0,63}$")
#: The holdout belongs to the evaluator. This code must not be able to make or name one.
_BLIND = re.compile(r"hold.?outs?|held.?outs?|blind|sealed", re.IGNORECASE)
_TOP = (
    "schema", "name", "version", "status", "purpose", "grant_purpose", "audience", "as_of", "rights_checked_at", "release", "exclusion", "previous",
    "separate_from", "near_limit", "split", "counts", "items", "retired", "digest",
)
_COPIED = (
    "id", "kind", "digest", "source_id", "source_digest", "revision", "lineage", "family", "access_class", "state", "decision_checked", "role", "entity",
    "scope", "event_at", "published_at", "known_at", "fetched_at", "correction_of", "claim", "stance",
)
_ITEM = (*_COPIED, "grant", "corrected_at", "group", "split")


def _ms(value: object, what: str) -> int:
    t = utc_ms(value)
    return refuse("dataset_input", what) if t is None else t


def _name(value: object, what: str) -> str:
    if not isinstance(value, str) or _NAME.search(value) is None:
        refuse("dataset_input", what)
    if _BLIND.search(value):
        refuse("holdout_belongs_to_the_evaluator")
    return value


# What may be used


def descendants(materials: Sequence[Record], roots: Collection[str], *, copies: bool = False) -> set[str]:
    """Follow source and dependency links, including copies and corrections for evaluation exclusions."""
    if not roots:
        return set()
    below: dict[str, list[str]] = defaultdict(list)
    by_copy: dict[tuple[str, str], list[str]] = defaultdict(list)
    copy_keys: dict[str, tuple[tuple[str, str], ...]] = {}
    for m in materials:
        i = m["id"]
        parents = {i, m["source_id"], *m["lineage"], *m["original_ids"], *m["depends_on"]}
        if copies and m["correction_of"]:
            parents.add(m["correction_of"])
        for parent in parents:
            below[parent].append(i)
        if copies:
            identities = {("source_digest", m["source_digest"])}
            if m["kind"] == "observation":
                identities.update(_partition_marks(m))
            elif m["kind"] == "passage":
                identities.add(("digest", m["digest"]))
            copy_keys[i] = tuple(identities)
            for key in copy_keys[i]:
                by_copy[key].append(i)
    pending, seen = deque(roots), set()
    while pending:
        parent = pending.popleft()
        linked = below.pop(parent, [])
        for key in copy_keys.get(parent, ()):
            linked.extend(by_copy.pop(key, ()))
        for i in linked:
            if i not in seen:
                seen.add(i)
                pending.append(i)
    return seen


def right_problem(grant: Any, sources: Collection[str], *, purpose: str, grant_purpose: str, audience: str, at: float) -> str | None:
    """None when the grant is for one of these sources and permits every use that the purpose needs."""
    if grant is None:
        return "no_grant"
    if check_grant(grant)["source_id"] not in sources:
        return "grant_for_other_source"
    return next((why for use in PURPOSES[purpose][0] if (why := grant_allows(grant, use=use, purpose=grant_purpose, audience=audience, at=at))), None)


def _problem(m: Record, *, purpose: str, corrected: Mapping[str, str], at: int) -> str | None:
    """The first reason why a material that was known then is left out."""
    if m["facts"] != "given":
        return f"facts_{m['facts']}"
    if purpose != "research":
        if m["id"] in corrected:
            return "corrected"
        if "block" in m and m["block"]["finality"] != "finalized":
            return "block_not_finalized"
    # An old text that was refuted or replaced can be shown as history. It must not teach or test anything.
    if purpose in ("evaluation", "training") and m["state"] in ("rejected", "superseded"):
        return f"source_{m['state']}"
    expires = m["review_expires_at"]
    return "review_expired" if expires is not None and _ms(expires, "review_expires_at") <= at else None


def _known_at(m: Record) -> int | None:
    """When a reader could first have it. A passage also has to be valid, because retrieval uses that date."""
    if m["known_at"] is None:
        return None
    known = _ms(m["known_at"], "known_at")
    return max(known, _ms(m["valid_from"], "valid_from")) if m["valid_from"] else known


def _corrects(m: Record) -> list[tuple[str, str]]:
    """(ID of the old text, when the correction was known). Without that time, the day on which we had it is the latest possible one."""
    since = m["known_at"] or m["fetched_at"]
    return [(old, since) for old in (m["correction_of"], *m["supersedes"]) if old] if since else []


def corrections_of(facts: Iterable[Any]) -> list[tuple[str, str]]:
    """The corrections of all facts, also of those whose passage no release shows any more."""
    return [x for f in facts for x in _corrects({**check_facts(f), "supersedes": []})]


def known_corrections(
    materials: Sequence[Record], cut: int, corrections: Iterable[tuple[str, str]] = (),
) -> dict[str, str]:
    """The earliest known correction to each item, even if the correcting item is no longer usable."""
    corrected: dict[str, str] = {}
    for old, since in (*corrections, *(x for m in materials for x in _corrects(m))):
        if _ms(since, "correction") <= cut:
            corrected[old] = min(corrected.get(old, since), since, key=lambda value: (_ms(value, "correction"), value))
    return corrected


# What belongs together


def _partition_marks(m: Mapping[str, Any]) -> set[tuple[str, str]]:
    if m["kind"] == "observation":
        point = [m[k] for k in ("entity", "scope", "event_at")]
        marks = {("reading", digest([*point, m["digest"]]))}
        # Uncorrected observations of the same point can reveal each other even when the feeds disagree.
        # An explicit correction is still a new dated fact. Copies of it remain linked by the reading mark.
        if m["correction_of"] is None:
            marks.add(("observed_point", digest([*point, m["role"]])))
        return marks
    if m["kind"] != "passage":
        return set()
    return {
        ("digest", m["digest"]), ("source_digest", m["source_digest"]),
        *(("source", s) for s in m["lineage"]), *((k, m[k]) for k in ("family", "claim") if m[k]),
    }


def excluded_materials(materials: Sequence[Record], exclusion: Any) -> set[str]:
    """Apply exclusions to copies of a marked object or passage as well as its descendants."""
    return descendants(materials, {m["id"] for m in materials if material_excluded(exclusion, m)}, copies=True)


def _groups(items: Sequence[Record], near: Iterable[tuple[str, str, int]], by_time: bool) -> dict[str, list[str]]:
    """Name of the group -> its members. The name follows from its smallest ID, so the order of the input does not matter."""
    up: dict[str, str] = {}

    def root(x: str) -> str:
        while (y := up.get(x, x)) != x:
            up[x] = up.get(y, y)
            x = up[x]
        return x

    def join(a: str, b: str) -> None:
        small, large = sorted((root(a), root(b)), key=u16)
        if small != large:
            up[large] = small

    first: dict[tuple[str, str], str] = {}
    present = {m["id"] for m in items}
    for m in items:
        keys = _partition_marks(m)
        if m["group"]:
            keys.add(("group", m["group"]))
        for key in keys:
            join(m["id"], first.setdefault(key, m["id"]))
        links = [*m["depends_on"], *m["supersedes"]]
        # In a split by time a correction may fall into the later part. The old value was right to use before it.
        if m["correction_of"] and not by_time:
            links.append(m["correction_of"])
        for other in links:
            if other in present:
                join(m["id"], other)
    for a, b, _ in near:
        join(a, b)
    out: dict[str, list[str]] = {}
    for i in sorted(present, key=u16):
        out.setdefault(root(i), []).append(i)
    return {f"grp_{sha256(r)[:24]}": ids for r, ids in out.items()}


# Splits


def check_split(split: Any, as_of: int) -> Record:
    """{"method": "none"} | {"method": "group", "salt", "shares": {name: number}} | {"method": "time", "cuts": [{"split", "until"}], "embargo_days"}.

    The last cut has until null: it goes up to as_of.
    """
    method = split.get("method") if isinstance(split, dict) else None
    if method == "none" and has_exactly(split, ("method",)):
        return split
    if method == "group" and has_exactly(split, ("method", "salt", "shares")):
        shares = split["shares"]
        salted = isinstance(split["salt"], str) and split["salt"] != ""
        if salted and isinstance(shares, dict) and 2 <= len(shares) <= 8 and all(is_int(n, 1) for n in shares.values()):
            for name in shares:
                _name(name, "split name")
            return split
    if method == "time" and has_exactly(split, ("method", "cuts", "embargo_days")):
        cuts = split["cuts"]
        if isinstance(cuts, list) and 2 <= len(cuts) <= 8 and is_int(split["embargo_days"], 0) and all(has_exactly(c, ("split", "until")) for c in cuts):
            names = [_name(c["split"], "split name") for c in cuts]
            ends = [_ms(c["until"], "until") for c in cuts[:-1]]
            if len(set(names)) == len(names) and cuts[-1]["until"] is None and all(a < b for a, b in zip(ends, [*ends[1:], as_of + 1], strict=True)):
                return split
    refuse("split_malformed")


def _by_share(split: Record, name: str) -> str:
    """The same group always gets the same split, whatever else is in the dataset."""
    n = int(digest([split["salt"], name]), 16) % sum(split["shares"].values())
    for s in sorted(split["shares"], key=u16):
        n -= split["shares"][s]
        if n < 0:
            return s
    raise AssertionError


def _by_time(split: Record, times: Sequence[int]) -> str | None:
    """A group goes where its latest member belongs. None: a member stands in the embargo before a cut that its group has passed.

    The first part must not hold what was only learned later, so a group is never put into an earlier part than its latest member.
    """
    embargo = split["embargo_days"] * 86_400_000
    latest = max(times)
    for c in split["cuts"]:
        until = None if c["until"] is None else _ms(c["until"], "until")
        if until is None or latest < until - embargo:
            return c["split"]
        if latest < until:
            return None
    raise AssertionError


def _assign(
    split: Record, groups: Mapping[str, list[str]], times: Mapping[str, int], before: Mapping[str, str],
) -> tuple[dict[str, str | None], dict[str, str]]:
    """(split of every kept ID, reason for every dropped ID). before: what an earlier version of this dataset decided."""
    placed: dict[str, str | None] = {}
    dropped: dict[str, str] = {}
    for name, ids in groups.items():
        if split["method"] == "none":
            placed |= dict.fromkeys(ids)
            continue
        had = {before[i] for i in ids if i in before}
        if len(had) > 1:
            # A new text connects two groups that are already on different sides. Whatever is chosen, one side has seen the other.
            dropped |= dict.fromkeys(ids, "split_conflict")
            continue
        if had and split["method"] == "time":
            # A late member must not move a group that was already used. The late member goes, and the group stays where it was.
            old = [i for i in ids if i in before]
            dropped |= dict.fromkeys((i for i in ids if i not in before), "split_conflict") if _by_time(split, [times[i] for i in ids]) not in had else {}
            ids = [i for i in ids if i not in dropped] if _by_time(split, [times[i] for i in old]) in had else ids
        at = _by_time(split, [times[i] for i in ids]) if split["method"] == "time" else next(iter(had), None) or _by_share(split, name)
        if at is None:
            dropped |= dict.fromkeys(ids, "embargo")
        elif had and at not in had:
            dropped |= dict.fromkeys(ids, "split_conflict")
        else:
            placed |= dict.fromkeys(ids, at)
    return placed, dropped


def partition_changes(manifest: Record, materials: Sequence[Record]) -> set[str]:
    """Revalidate partition boundaries using live material and the manifest's frozen cut dates."""
    split = manifest["split"]
    if split["method"] == "none":
        return set()
    by_time = split["method"] == "time"
    near = near_duplicates({m["id"]: m["text"] for m in materials if m["kind"] == "passage"}, limit=manifest["near_limit"])
    groups = _groups(materials, near, by_time)
    placed = {item["id"]: item["split"] for item in manifest["items"]}
    times = {m["id"]: _known_at(m) for m in materials} if by_time else {}
    changed: set[str] = set()
    for ids in groups.values():
        actual = {placed[i] for i in ids}
        if len(actual) > 1:
            changed.update(ids)
        elif by_time:
            known = [times[i] for i in ids]
            if any(t is None for t in known) or next(iter(actual)) != _by_time(split, [t for t in known if t is not None]):
                changed.update(ids)
    return changed


# Other datasets


def marks_of(items: Iterable[Mapping[str, Any]]) -> set[tuple[str, str]]:
    """Identities shared by copies, aliases and related passages."""
    out: set[tuple[str, str]] = set()
    for x in items:
        out.add(("id", x["id"]))
        out |= _partition_marks(x)
    return out


def _shared(items: Sequence[Record], groups: Mapping[str, list[str]], others: Sequence[Mapping[str, Any]], limit: int) -> set[str]:
    """IDs that another dataset must keep for itself, with their whole groups."""
    marks: set[tuple[str, str]] = set()
    texts: dict[str, str] = {}
    for n, o in enumerate(others):
        listed = check_dataset(o["manifest"])["items"]
        marks |= marks_of(listed)
        for x in listed:
            if x["kind"] != "passage":
                continue
            text = o["texts"].get(x["id"])
            if not isinstance(text, str) or sha256(text) != x["digest"]:
                refuse("other_dataset_text_missing", "near duplicates cannot be ruled out without it")
            texts[f"other.{n}.{x['id']}"] = text
    hit = {m["id"] for m in items if marks_of([m]) & marks}
    if texts:
        own = {m["id"]: m["text"] for m in items if m["kind"] == "passage"}
        for a, b, _ in near_duplicates({**own, **texts}, limit=limit):
            hit |= {x for x, y in ((a, b), (b, a)) if x in own and y in texts}
    return {i for ids in groups.values() if hit.intersection(ids) for i in ids}


def _sealed(body: Record) -> Record:
    return {**body, "digest": digest(body)}


def build_dataset(
    materials: Sequence[Record], *, name: str, version: int, purpose: str, audience: str, as_of: str, at: str, exclusion: Any,
    release: Mapping[str, Any] | None, withdrawn: Iterable[str], split: Record, grant_purpose: str | None = None, previous: Record | None = None,
    separate_from: Sequence[Mapping[str, Any]] = (), near_limit: int = LIMIT, corrections: Iterable[tuple[str, str]] = (),
) -> dict[str, Record]:
    """{"manifest", "report"}.

    as_of: nothing that became known later is in the manifest. at: the time for which rights, reviews and withdrawals are checked.
    withdrawn: IDs of records or sources, for example from ReleaseStore.revoked(). It has no default, so that nobody forgets it.
    separate_from: [{"manifest", "texts": {id: text}}], datasets that must not share a source, a family or a near duplicate with this one.
    corrections: from corrections_of(facts). A release hides a withdrawn correction, and the text that it corrected is still wrong.
    previous: the manifest of the version before. A group stays in the split that it once had, also after it was gone for a while.
    """
    if purpose not in PURPOSES:
        refuse("dataset_input", "purpose")
    fixed = PURPOSES[purpose][1]
    if (grant_purpose is None) == (fixed is None):
        refuse("dataset_input", "grant_purpose belongs to retrieval and embedding, and only to them")
    named = _name(fixed or grant_purpose, "grant_purpose")
    now, cut = _ms(at, "at"), _ms(as_of, "as_of")
    if cut > now or not is_int(version, 1) or isinstance(withdrawn, str | bytes):
        refuse("dataset_input", "as_of is after at, version, or withdrawn")
    split = check_split(split, cut)
    materials = sorted(materials, key=lambda m: u16(m["id"]))
    if len({m["id"] for m in materials}) != len(materials):
        refuse("duplicate_id")
    if split["method"] == "group" and any(m["kind"] == "observation" for m in materials):
        # Rows of one series know each other's neighbours in time.
        refuse("split_needs_time", "observations are split by time")
    before, retired = _before(previous, name, version, purpose, audience, named)
    if before and split["method"] == "none":
        refuse("dataset_input", "a later version must preserve its partitions")
    if previous is not None and _ms(previous["as_of"], "previous as_of") > cut:
        refuse("dataset_from_the_future", "previous manifest")

    left: dict[str, str] = {}
    gone = descendants(materials, set(withdrawn))
    tainted = excluded_materials(materials, exclusion)
    times: dict[str, int] = {}
    corrected = known_corrections(materials, cut, corrections)
    for m in materials:
        i, known = m["id"], _known_at(m) if m["facts"] == "given" else None
        if known is not None and known > cut:
            left[i] = "not_yet_known"
            continue
        if known is not None:
            times[i] = known
    for m in materials:
        i = m["id"]
        if i in left:
            continue
        if i in tainted:
            left[i] = "evaluation_material"
        elif i in gone:
            left[i] = "withdrawn"
        elif why := right_problem(m["grant"], m["lineage"], purpose=purpose, grant_purpose=named, audience=audience, at=now):
            left[i] = why
        elif i not in times and m["facts"] == "given":
            left[i] = "known_time_unknown"
    for m in materials:
        if m["id"] not in left and (why := _problem(m, purpose=purpose, corrected=corrected, at=now)):
            left[m["id"]] = why
    present = {m["id"] for m in materials}
    unavailable = set(left) | {parent for m in materials for parent in m["depends_on"] if parent not in present}
    for i in descendants(materials, unavailable):
        left.setdefault(i, "dependency_unavailable")
    kept = [m for m in materials if m["id"] not in left]
    near = near_duplicates({m["id"]: m["text"] for m in kept if m["kind"] == "passage"}, limit=near_limit)
    groups = _groups(kept, near, split["method"] == "time")
    left |= dict.fromkeys(_shared(kept, groups, separate_from, near_limit), "in_other_dataset")
    groups = {g: ids for g, ids in groups.items() if ids[0] not in left}
    placed, dropped = _assign(split, groups, times, before)
    left |= dropped
    group_of = {i: g for g, ids in groups.items() for i in ids}
    items = [
        {
            **{k: m[k] for k in _COPIED}, "grant": digest(m["grant"]), "corrected_at": corrected.get(m["id"]), "group": group_of[m["id"]],
            "split": placed[m["id"]],
            **({"block": m["block"], "observation_group": m["group"]} if "block" in m else {}),
        }
        for m in kept if m["id"] in placed
    ]
    # The manifest must be the same whether or not something came later, so later material leaves no trace in it. Neither does
    # material without a time, because it could be from later.
    out_then = {i: why for i, why in left.items() if i in times}
    listed = {x["id"] for x in items}
    manifest = _sealed({
        "schema": HISTORICAL_SCHEMA if any("block" in x for x in items) else SCHEMA,
        "name": _name(name, "name"), "version": version, "status": "not_approved", "purpose": purpose, "grant_purpose": named,
        "audience": _name(audience, "audience"), "as_of": as_of, "rights_checked_at": at,
        "release": None if release is None else {k: release[k] for k in ("channel", "generation", "manifest_sha256")},
        "exclusion": getattr(exclusion, "digest", None), "previous": None if previous is None else previous["digest"],
        "separate_from": sorted(o["manifest"]["digest"] for o in separate_from), "near_limit": near_limit, "split": split,
        "counts": _counts(items, out_then), "items": items,
        "retired": [{"id": i, "split": s} for i, s in sorted(retired.items(), key=lambda x: u16(x[0])) if i not in listed],
    })
    report = {
        "schema": "dsi.dataset-report.v1", "manifest_digest": manifest["digest"], "materials": len(materials), "kept": len(items),
        "left_out": [{"id": i, "reason": left[i]} for i in sorted(left, key=u16)], "reasons": dict(Counter(left.values())),
        "near_duplicates": [{"ids": [a, b], "percent": n} for a, b, n in near],
    }
    return {"manifest": check_dataset(manifest), "report": report}


def _before(
    previous: Record | None, name: str, version: int, purpose: str, audience: str, grant_purpose: str,
) -> tuple[dict[str, str], dict[str, str]]:
    if previous is None:
        if version != 1:
            refuse("dataset_input", "a later version needs the one before")
        return {}, {}
    p = check_dataset(previous)
    if (p["name"], p["purpose"], p["audience"], p["grant_purpose"]) != (name, purpose, audience, grant_purpose) or p["version"] != version - 1:
        refuse("dataset_input", "previous has to be the version before of the same dataset")
    had = {x["id"]: x["split"] for x in (*p["items"], *p["retired"])}
    return {i: s for i, s in had.items() if s is not None}, had


def _counts(items: Sequence[Record], left: Mapping[str, str]) -> Record:
    def by(key: str) -> dict[str, int]:
        return dict(Counter(str(x[key]) for x in items if x[key] is not None))

    return {
        "items": len(items), "groups": len({x["group"] for x in items}), "sources": len({x["source_id"] for x in items}),
        "splits": by("split"), "roles": by("role"), "kinds": by("kind"), "states": by("state"), "left_out": dict(Counter(left.values())),
    }


def check_dataset(m: Any) -> Record:
    """A manifest that still has its digest and keeps its own rules. That is no proof of who made it."""
    if not has_exactly(m, _TOP) or m["schema"] not in (SCHEMA, HISTORICAL_SCHEMA) or digest({k: v for k, v in m.items() if k != "digest"}) != m["digest"]:
        refuse("dataset_manifest_changed")
    items, cut, names = m["items"], _ms(m["as_of"], "as_of"), None
    split = check_split(m["split"], cut)
    if split["method"] != "none":
        names = set(split["shares"]) if split["method"] == "group" else {c["split"] for c in split["cuts"]}
    wrong = m["purpose"] not in PURPOSES or m["status"] != "not_approved" or not is_int(m["version"], 1)
    if wrong or not isinstance(items, list):
        refuse("dataset_manifest_malformed")
    historical = False
    for x in items:
        has_block = isinstance(x, dict) and "block" in x
        fields = (*_ITEM, "block", "observation_group") if has_block else _ITEM
        if not has_exactly(x, fields) or not is_digest(x["digest"]) or not is_digest(x["source_digest"]):
            refuse("dataset_manifest_malformed")
        if has_block:
            check_historical(x, "dataset_manifest_malformed")
            if x["kind"] != "observation" or (m["purpose"] != "research" and x["block"]["finality"] != "finalized"):
                refuse("dataset_manifest_malformed", "historical finality")
            historical = True
    if historical != (m["schema"] == HISTORICAL_SCHEMA):
        refuse("dataset_manifest_malformed", "historical schema")
    ids = [x["id"] for x in items]
    if ids != sorted(set(ids), key=u16):
        refuse("dataset_manifest_malformed", "order or a repeated ID")
    if any(_ms(x["known_at"], "known_at") > cut for x in items):
        refuse("dataset_from_the_future")
    if cut > _ms(m["rights_checked_at"], "rights_checked_at"):
        refuse("dataset_from_the_future")
    fixed = PURPOSES[m["purpose"]][1]
    if fixed is not None and m["grant_purpose"] != fixed:
        refuse("dataset_manifest_malformed", "grant purpose")
    _name(m["grant_purpose"], "grant_purpose")
    sides: dict[str, Any] = {}
    if any(sides.setdefault(x["group"], x["split"]) != x["split"] or (x["split"] is None if names else x["split"] is not None) for x in items):
        refuse("group_on_two_sides")
    if names and any(x["split"] not in names for x in items):
        refuse("dataset_manifest_malformed", "split name")
    if names:
        marked_sides: dict[tuple[str, str], str] = {}
        if any(marked_sides.setdefault(mark, x["split"]) != x["split"] for x in items for mark in _partition_marks(x)):
            refuse("group_on_two_sides")
    if m["counts"] != _counts(items, {}) | {"left_out": m["counts"].get("left_out")}:
        refuse("dataset_manifest_malformed", "counts")
    return m
