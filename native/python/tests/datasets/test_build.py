"""Rights, point-in-time, duplicates and splits of a dataset manifest."""

from __future__ import annotations

import json
import random
from typing import Any

import pytest
from datasets.dataset_support import ALL, AT, CUTS, SHARES, build, grant, ids, left, passage, row, splits
from knowledge.knowledge_support import code, key

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.datasets.build import PURPOSES, check_dataset
from dsi_intelligence.datasets.materials import from_observations
from dsi_intelligence.knowledge.release.exclusion import exclusion_list

COPY = "The reserve factor of the market sends a part of the interest to the treasury and the rest to the suppliers of the pool"


# Rights


@pytest.mark.parametrize("purpose", PURPOSES)
def test_every_right_that_a_purpose_needs_is_needed(purpose: str) -> None:
    uses, _ = PURPOSES[purpose]
    assert ids(build([passage("a")], purpose=purpose)) == ["a"]
    # The contract refuses a grant for retrieval without storage, so what needs a right goes with it.
    needs = {"storage": ("rag",), "indexing": ("rag", "embedding")}
    for use in ALL:
        off = {use, *needs.get(use, ())}
        r = build([passage("a", grant=grant("a", rights={**ALL, **dict.fromkeys(off, False)}))], purpose=purpose)
        assert (ids(r) == []) == (not off.isdisjoint(uses))


@pytest.mark.parametrize("purpose", ["evaluation", "research", "training"])
def test_a_grant_for_engineering_work_gives_no_right_to_evaluate_study_or_train(purpose: str) -> None:
    r = build([passage("a", grant=grant("a", purposes=["engineering"]))], purpose=purpose)
    assert ids(r) == [] and left(r) == {"a": "purpose_not_granted"}


def test_no_grant_an_expired_grant_and_another_audience_leave_a_source_out() -> None:
    r = build([
        passage("a", grant=None), passage("b", grant=grant("b", expires_at="2026-05-01T00:00:00Z")), passage("c", grant=grant("c", audience=["someone"])),
    ])
    assert ids(r) == [] and left(r)["a"] == "no_grant" and len(set(left(r).values())) == 3


def test_missing_ineligible_and_future_parents_exclude_descendants() -> None:
    at = "2026-03-01T00:00:00Z"
    parent = passage("parent", known_at="2026-04-01T00:00:00Z")
    child = passage("child", depends_on=["doc.parent"])
    leaf = passage("leaf", depends_on=["doc.child"])
    control = passage("unrelated")
    for materials in ([child, leaf], [parent, child, leaf], [{**parent, "known_at": at, "grant": None}, child, leaf]):
        result = build([control, *materials], as_of=at)
        assert ids(result) == ["unrelated"]
        assert left(result)["child"] == left(result)["leaf"] == "dependency_unavailable"


def test_a_grant_for_another_source_is_none() -> None:
    assert left(build([passage("a", grant=grant("b"))])) == {"a": "grant_for_other_source"}


def test_the_caller_cannot_pass_another_purpose_for_a_fixed_one() -> None:
    assert code(lambda: build([passage("a")], purpose="training", grant_purpose="engineering")) == "dataset_input"
    assert code(lambda: build([passage("a")], purpose="everything")) == "dataset_input"


# What was known then


def test_material_from_the_future_changes_nothing_in_the_manifest() -> None:
    old = [passage("a"), passage("b")]
    late = [
        passage("c", known_at="2026-03-02T00:00:00Z", supersedes=["doc.a"]), passage("d", known_at="2026-03-02T00:00:00Z", correction_of="doc.b"),
        passage("e", known_at=None), passage("f", facts="missing", known_at=None),
    ]
    then = {"as_of": "2026-03-01T00:00:00Z"}
    r = build(old + late, **then)
    assert r["manifest"] == build(old, **then)["manifest"]
    assert left(r) == {"c": "not_yet_known", "d": "not_yet_known", "e": "known_time_unknown", "f": "facts_missing"}


def test_a_historical_successor_cannot_inherit_a_later_manifest() -> None:
    previous = build([passage("later", known_at="2026-04-01T00:00:00Z")])["manifest"]
    assert code(lambda: build([], version=2, previous=previous, as_of="2026-03-01T00:00:00Z")) == "dataset_from_the_future"


def test_a_source_counts_from_the_moment_it_was_known_and_not_from_its_event() -> None:
    m = passage("a", event_at="2025-10-01T00:00:00Z", known_at="2026-03-01T00:00:00Z")
    assert ids(build([m], as_of="2026-02-28T23:59:59Z")) == [] and ids(build([m], as_of="2026-03-01T00:00:00Z")) == ["a"]
    assert ids(build([passage("a", valid_from="2026-04-01T00:00:00Z")], as_of="2026-03-01T00:00:00Z")) == []


def test_a_correction_replaces_the_old_text_only_after_it_was_known_and_history_stays_for_research() -> None:
    ms = [passage("a"), passage("b", known_at="2026-03-01T00:00:00Z", correction_of="doc.a")]
    assert ids(build(ms, as_of="2026-02-01T00:00:00Z")) == ["a"]
    assert left(build(ms)) == {"a": "corrected"}
    r = build(ms, purpose="research")
    assert [(x["id"], x["corrected_at"]) for x in r["manifest"]["items"]] == [("doc.a", "2026-03-01T00:00:00Z"), ("doc.b", None)]


def test_a_withdrawn_correction_does_not_bring_the_wrong_text_back() -> None:
    ms = [passage("a"), passage("b", correction_of="doc.a")]
    assert left(build(ms, withdrawn=["doc.b"])) == {"a": "corrected", "b": "withdrawn"}


def test_earliest_correction_is_selected_by_time_when_timestamp_precision_differs() -> None:
    earlier = "2026-03-01T00:00:00Z"
    later = "2026-03-01T00:00:00.500Z"
    corrections = [("doc.a", when) for when in (later, earlier)]
    manifest = build([passage("a")], purpose="research", corrections=corrections)["manifest"]
    assert manifest["items"][0]["corrected_at"] == earlier


def test_a_correction_without_its_time_counts_from_the_day_we_had_it() -> None:
    ms = [passage("a"), passage("b", known_at=None, fetched_at="2026-03-01T00:00:00Z", correction_of="doc.a")]
    assert left(build(ms)) == {"a": "corrected", "b": "known_time_unknown"} and ids(build(ms, as_of="2026-02-28T00:00:00Z")) == ["a"]


def test_refuted_and_replaced_texts_do_not_teach_and_an_old_review_ends_the_use() -> None:
    ms = [passage("a", state="rejected"), passage("b", state="superseded"), passage("c", review_expires_at="2026-05-01T00:00:00Z")]
    assert left(build(ms, purpose="training")) == {"a": "source_rejected", "b": "source_superseded", "c": "review_expired"}
    assert left(build([passage("d", review_expires_at=AT)])) == {"d": "review_expired"}, "the end is not part of the time"
    assert ids(build(ms, purpose="research")) == ["a", "b"]


# Withdrawn and evaluation material


@pytest.mark.parametrize("name", ["doc.a", key("a")])
def test_a_withdrawal_reaches_everything_that_was_made_from_it(name: str) -> None:
    ms = [
        passage("a"), passage("b", depends_on=["doc.a"]), passage("c", depends_on=["doc.b"]), passage("d", lineage=sorted([key("d"), key("a")])), passage("e"),
    ]
    want = {"a": "withdrawn", "b": "withdrawn", "c": "withdrawn"} | ({"d": "withdrawn"} if name != "doc.a" else {})
    assert left(build(ms, withdrawn=[name])) == want


def test_evaluation_material_and_what_depends_on_it_never_gets_in() -> None:
    ms = [passage("a"), passage("b", depends_on=["doc.a"]), passage("c")]
    r = build(ms, exclusion=exclusion_list(version="v1", digests=[ms[0]["digest"]]))
    assert left(r) == {"a": "evaluation_material", "b": "evaluation_material"} and ids(r) == ["c"]
    assert ids(build(ms, exclusion=None)) == [], "without the list of the evaluation owner nothing is usable"


@pytest.mark.parametrize("name", ["holdout", "hold-out", "held_out", "blind-set", "sealed"])
def test_this_code_cannot_make_a_holdout(name: str) -> None:
    split = {"method": "group", "salt": "s", "shares": {"train": 1, name: 1}}
    assert code(lambda: build([passage("a")], split=split)) == "holdout_belongs_to_the_evaluator" == code(lambda: build([passage("a")], name=name))


# Groups and splits


def related() -> list[tuple[str, list[dict[str, Any]]]]:
    return [
        ("same source", [passage("a", source="s"), passage("b", source="s")]),
        ("ancestor", [passage("a"), passage("b", lineage=sorted([key("a"), key("b")]))]),
        ("same text", [passage("a", COPY), passage("b", COPY)]),
        ("copy with other figures and case", [passage("a", COPY + " by 10 percent"), passage("b", COPY.upper() + " by 25 percent")]),
        ("excerpt", [passage("a", COPY), passage("b", COPY + " " + " ".join(f"other{n}" for n in range(80)))]),
        ("family", [passage("a", family="f"), passage("b", family="f")]),
        ("claim", [passage("a", claim="c", stance="for"), passage("b", claim="c", stance="against")]),
        ("group", [passage("a", group="incident-1"), passage("b", group="incident-1")]),
        ("dependency", [passage("a"), passage("b", depends_on=["doc.a"])]),
        ("over a third one", [passage("a", family="f"), passage("b", group="g"), passage("c", family="f", group="g")]),
    ]


@pytest.mark.parametrize("ms", [pytest.param(ms, id=name) for name, ms in related()])
def test_related_materials_never_stand_on_two_sides(ms: list[dict[str, Any]]) -> None:
    for n in range(12):
        r = build(ms, split={**SHARES, "salt": f"s{n}", "shares": {"train": 1, "dev": 1}})
        assert len(r["manifest"]["items"]) == len(ms) and len(set(splits(r).values())) == 1 and r["manifest"]["counts"]["groups"] == 1


def test_texts_about_the_same_subject_that_are_no_copies_stay_apart() -> None:
    other = "The liquidation bonus of the market is paid by the borrower and goes to the account that repays the debt of the position"
    assert build([passage("a", COPY), passage("b", other)])["manifest"]["counts"]["groups"] == 2


def test_the_same_input_in_any_order_gives_the_same_bytes() -> None:
    ms = [passage(f"n{i}", family=f"f{i % 7}") for i in range(30)]
    first = build(ms, split=SHARES)
    for n in range(5):
        random.Random(n).shuffle(ms)
        assert build(ms, split=SHARES) == first
    assert set(splits(first).values()) == {"train", "dev"}


def test_a_group_keeps_its_split_when_the_dataset_grows_or_the_shares_change() -> None:
    ms = [passage(f"n{i}") for i in range(20)]
    one = build(ms, split=SHARES)
    # n00 sorts before n0, so the name of the group changes. Its split must not.
    more = [*ms, *(passage(f"n{i}0", source=f"n{i}") for i in range(20) if i > 1)]
    two = build(more, split={**SHARES, "salt": "other"}, version=2, previous=one["manifest"])
    assert splits(one).items() <= splits(two).items() and two["manifest"]["previous"] == one["manifest"]["digest"]


def test_a_member_that_was_gone_comes_back_to_the_same_side() -> None:
    ms = [passage(f"n{i}") for i in range(12)]
    one = build(ms, split=SHARES)["manifest"]
    two = build(ms[6:], split=SHARES, version=2, previous=one)["manifest"]
    assert len(two["retired"]) == 6
    three = build(ms, split={**SHARES, "salt": "other"}, version=3, previous=two)
    assert splits(three) == splits({"manifest": one}) and three["manifest"]["retired"] == []


def test_a_new_text_that_connects_two_sides_removes_both_groups() -> None:
    ms = [passage(f"n{i}", family=f"f{i}") for i in range(20)]
    one = build(ms, split=SHARES)
    at = splits(one)
    a, b = next(i for i in at if at[i] == "train"), next(i for i in at if at[i] == "dev")
    bridge = passage("z", family=f"f{a[1:]}", group="g")
    ms = [{**m, "group": "g"} if m["id"] == f"doc.{b}" else m for m in ms]
    two = build([*ms, bridge], split=SHARES, version=2, previous=one["manifest"])
    assert left(two) == dict.fromkeys((a, b, "z"), "split_conflict")


def test_a_split_by_time_puts_a_group_where_its_latest_member_is() -> None:
    r = build([
        passage("a"), passage("b", source="s"), passage("c", source="s", known_at="2026-04-01T00:00:00Z"), passage("d", known_at="2026-02-25T00:00:00Z"),
    ], split={**CUTS, "embargo_days": 7})
    assert splits(r) == {"a": "train", "b": "dev", "c": "dev"} and left(r) == {"d": "embargo"}


def test_a_late_member_does_not_move_a_group_that_was_already_used() -> None:
    a, late = passage("a", source="s"), passage("b", source="s", known_at="2026-04-01T00:00:00Z")
    one = build([a], split=CUTS)["manifest"]
    two = build([a, late], split=CUTS, version=2, previous=one)
    assert splits(two) == {"a": "train"} and left(two) == {"b": "split_conflict"}


def test_a_later_version_needs_the_one_before() -> None:
    one = build([passage("a")])["manifest"]
    assert code(lambda: build([passage("a")], version=2)) == "dataset_input" == code(lambda: build([passage("a")], version=3, previous=one))
    assert code(lambda: build([passage("a")], version=2, previous=one, purpose="embedding")) == "dataset_input"
    assert code(lambda: build([passage("a")], version=2, previous={**one, "version": 1, "name": "x"})) == "dataset_manifest_changed"


# Rows


def test_rows_keep_old_and_corrected_values_apart() -> None:
    old = row("1.5", "2026-01-06T00:00:00Z")
    new = row("1.7", "2026-03-05T00:00:00Z", correction_of=old["id"])
    ms = from_observations([old, new, row(None, "2026-01-07T00:00:00Z")], grants=[grant("feed")], role="oracle")
    r = build(ms, purpose="research", split=CUTS)
    by = {x["id"]: x for x in r["manifest"]["items"]}
    assert by[old["id"]]["split"] == "train" and by[new["id"]]["split"] == "dev" and by[old["id"]]["corrected_at"] == "2026-03-05T00:00:00Z"
    assert len(by) == 3 and "1.5" not in json.dumps(r["manifest"]) + json.dumps(r["report"])


def test_mirrored_readings_stay_together_across_temporal_cohorts() -> None:
    first = row("1.5", "2026-01-06T00:00:00Z")
    mirror = row("1.5", "2026-03-05T00:00:00Z", source="mirror")
    disagreement = row("1.7", "2026-03-06T00:00:00Z", source="other")
    later_point = row("1.5", "2026-01-07T00:00:00Z", event="2026-01-06T00:00:00Z")
    ms = from_observations([first, mirror, disagreement, later_point], grants=list(map(grant, ("feed", "mirror", "other"))), role="oracle")
    by_id = {x["id"]: x for x in build(ms, split=CUTS)["manifest"]["items"]}
    assert by_id[first["id"]]["group"] == by_id[mirror["id"]]["group"]
    assert by_id[first["id"]]["split"] == by_id[mirror["id"]]["split"] == by_id[disagreement["id"]]["split"] == "dev"
    assert by_id[later_point["id"]]["split"] == "train"
    protected = {"manifest": build(ms[1:2], purpose="evaluation")["manifest"], "texts": {}}
    checked = build([ms[0], *ms[2:]], split=CUTS, separate_from=[protected])
    assert ids(checked) == [later_point["id"]]
    assert set(left(checked).values()) == {"in_other_dataset"}


def test_rows_are_not_split_at_random_and_a_source_without_a_grant_is_left_out() -> None:
    ms = from_observations([row("1", "2026-01-06T00:00:00Z")], grants=[], role="oracle")
    assert code(lambda: build(ms, purpose="research", split=SHARES)) == "split_needs_time"
    assert build(ms, purpose="research")["report"]["reasons"] == {"no_grant": 1}
    assert code(lambda: from_observations([], grants=[grant("feed"), grant("feed")], role="oracle")) == "several_grants"


# Two datasets


def test_a_dataset_takes_nothing_that_another_one_keeps_for_itself() -> None:
    held = [passage("t1", COPY), passage("t2", family="f")]
    other = {"manifest": build(held, purpose="evaluation")["manifest"], "texts": {m["id"]: m["text"] for m in held}}
    ms = [
        passage("a", COPY + " today"), passage("b", group="g"), passage("c", family="f", group="g"), passage("d", lineage=sorted([key("d"), key("t1")])),
        passage("e"),
    ]
    r = build(ms, purpose="training", separate_from=[other])
    assert ids(r) == ["e"] and set(left(r).values()) == {"in_other_dataset"}
    assert r["manifest"]["separate_from"] == [other["manifest"]["digest"]]
    for texts in ({}, {**other["texts"], "doc.t1": "another text"}):
        assert code(lambda texts=texts: build(ms, separate_from=[{**other, "texts": texts}])) == "other_dataset_text_missing"


def test_same_source_object_is_kept_on_one_side_and_excluded_from_comparison_dataset() -> None:
    early = passage("early")
    later = passage("alias", source_digest=early["source_digest"], known_at="2026-04-01T00:00:00Z")
    manifest = build([early, later], split=CUTS)["manifest"]
    assert {x["split"] for x in manifest["items"]} == {"dev"}
    assert manifest["counts"]["groups"] == 1
    other = {"manifest": build([early], purpose="evaluation")["manifest"], "texts": {early["id"]: early["text"]}}
    assert left(build([later], purpose="training", separate_from=[other])) == {"alias": "in_other_dataset"}

    # Even a new self-consistent checksum and split counts cannot separate this source object.
    manifest["items"][1].update(split="train", group="grp_forged")
    manifest["counts"].update(groups=2, splits={"dev": 1, "train": 1})
    manifest["digest"] = digest({k: v for k, v in manifest.items() if k != "digest"})
    assert code(lambda: check_dataset(manifest)) == "group_on_two_sides"


# The manifest itself


def test_a_manifest_has_no_text_and_says_that_nobody_approved_it() -> None:
    m = build([passage("a", COPY)])["manifest"]
    assert COPY not in json.dumps(m) and m["status"] == "not_approved" and check_dataset(m) == m


@pytest.mark.parametrize("change", [
    lambda m: m["items"][0].update(split="dev" if m["items"][0]["split"] == "train" else "train"),
    lambda m: m["items"][0].update(known_at="2026-12-01T00:00:00Z"), lambda m: m["items"].reverse(), lambda m: m.update(status="approved"),
    lambda m: m.update(purpose="anything"), lambda m: m["counts"].update(items=99), lambda m: m.update(extra=1), lambda m: m["items"][0].pop("group"),
    lambda m: m["items"][0].update(source_digest="not-a-digest"),
])
def test_a_changed_manifest_is_refused_also_with_a_new_digest(change: Any) -> None:
    m = json.loads(json.dumps(build([passage("a", source="s"), passage("b", source="s")], split=SHARES)["manifest"]))
    change(m)
    assert code(lambda: check_dataset(m)) == "dataset_manifest_changed"
    m["digest"] = digest({k: v for k, v in m.items() if k != "digest"})
    assert code(lambda: check_dataset(m)) is not None


@pytest.mark.parametrize("split", [
    None, {}, {"method": "random"}, {"method": "none", "salt": "s"}, {**SHARES, "salt": ""}, {**SHARES, "shares": {"train": 1}}, {**SHARES, "shares": {"train": 1, "dev": 0}},
    {**SHARES, "shares": {"train": 1, "dev": True}}, {**CUTS, "embargo_days": -1}, {**CUTS, "cuts": CUTS["cuts"][:1]},
    {**CUTS, "cuts": CUTS["cuts"][::-1]}, {**CUTS, "cuts": [{"split": "train", "until": "2027-01-01T00:00:00Z"}, {"split": "dev", "until": None}]},
])
def test_a_malformed_split_is_refused(split: Any) -> None:
    assert code(lambda: build([passage("a")], split=split)) in ("split_malformed", "dataset_input")


@pytest.mark.parametrize("over", [
    {"as_of": "2026-07-01T00:00:00Z"}, {"as_of": "yesterday"}, {"at": None}, {"version": 0}, {"name": "../x"}, {"withdrawn": "doc.a"}, {"near_limit": 0},
])
def test_a_malformed_request_is_refused(over: dict[str, Any]) -> None:
    assert code(lambda: build([passage("a")], **over)) is not None


def test_an_empty_dataset_and_a_repeated_id() -> None:
    assert build([], split=SHARES)["manifest"]["counts"]["items"] == 0 and AT
    assert code(lambda: build([passage("a"), passage("a")])) == "duplicate_id"
