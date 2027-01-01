"""Facts and rows, use and withdrawal of a dataset, and its snapshot."""

from __future__ import annotations

from functools import partial
from typing import Any

import pytest
from datasets.dataset_support import AT, CUTS, SHARES, build, facts, grant, passage, row, scope
from knowledge.knowledge_support import NONE, code, decision_for, key

from dsi_intelligence.core.canonical import digest, loads
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.datasets.facts import check_facts, check_observation
from dsi_intelligence.datasets.materials import from_observations
from dsi_intelligence.datasets.near import near_duplicates
from dsi_intelligence.datasets.snapshot import check_snapshot, take_snapshot
from dsi_intelligence.datasets.use import DERIVED_SCHEMA, ON_WITHDRAWAL, approve_use, dataset_impact, overlap, recheck_dataset, use_subject
from dsi_intelligence.knowledge.release.exclusion import exclusion_list

LATE = {"decided_at": "2026-05-20T00:00:00Z", "expires_at": "2026-07-01T00:00:00Z"}


def test_exclusion_is_closed_over_descendants_and_renamed_copies() -> None:
    root = passage("root")
    derived = passage("derived", depends_on=[root["id"]])
    alias = passage("alias", derived["text"])
    unrelated = passage("separate")
    materials = [root, derived, alias, unrelated]
    synthetic = exclusion_list(version="fixture", ids=[root["id"]])
    manifest = build(materials)["manifest"]
    checked = recheck_dataset(manifest, materials, at=AT, exclusion=synthetic, withdrawn=[])
    assert {x["id"] for x in checked["problems"]} == {root["id"], derived["id"], alias["id"]}
    assert [x["id"] for x in build(materials, exclusion=synthetic)["manifest"]["items"]] == [unrelated["id"]]


def test_resealed_split_cannot_move_a_late_observation_into_training() -> None:
    material = from_observations([row("1.5", "2026-04-04T00:00:00Z")], grants=[grant("feed")], role="oracle")
    manifest = build(material, split=CUTS)["manifest"]
    [item] = manifest["items"]
    assert item["split"] == "dev"
    item["split"] = "train"
    manifest["counts"]["splits"] = {"train": 1}
    manifest["digest"] = digest({k: v for k, v in manifest.items() if k != "digest"})
    result = recheck_dataset(manifest, material, at=AT, exclusion=NONE, withdrawn=[])
    assert result["problems"] == [{"id": item["id"], "reason": "split_changed"}]


def test_resealed_group_labels_cannot_split_a_near_duplicate() -> None:
    base = "deposits cover liabilities when the lending pool remains active"
    materials = [passage("recipe", base), passage("variant", f"{base} and reserve funds remain available")]
    manifest = build(materials, split=SHARES)["manifest"]
    first, second = manifest["items"]
    assert first["group"] == second["group"]
    second["group"] = "grp_" + "f" * 24
    second["split"] = next(s for s in SHARES["shares"] if s != first["split"])
    manifest["counts"].update(groups=2, splits={first["split"]: 1, second["split"]: 1})
    manifest["digest"] = digest({k: v for k, v in manifest.items() if k != "digest"})
    result = recheck_dataset(manifest, materials, at=AT, exclusion=NONE, withdrawn=[])
    assert result["problems"] == [{"id": item["id"], "reason": "split_changed"} for item in (first, second)]


# Facts and rows


@pytest.mark.parametrize("over", [
    {"known_at": None}, {"known_at": "2026-01-10"}, {"unknown": {}}, {"unknown": {"event_at": "", "published_at": "x"}}, {"role": "anything"},
    {"published_at": "2026-02-01T00:00:00Z", "unknown": {"event_at": "none"}}, {"fetched_at": "2026-01-01T00:00:00Z"}, {"extra": 1},
    {"scope": scope(deployment="0xabc")}, {"scope": {"network": "x"}}, {"correction_of": "doc.a"}, {"record_id": "/etc/passwd"},
])
def test_facts_that_are_not_complete_are_refused(over: dict[str, Any]) -> None:
    f = facts(passage("a"))
    assert check_facts(f) == f and code(lambda: check_facts({**f, **over})) == "facts_malformed"


@pytest.mark.parametrize("over", [
    {"values": {}}, {"values": {"price": 1.5}}, {"values": {"price": None}}, {"missing": {"price": "x"}}, {"known_at": None},
    {"known_at": "2026-06-30T00:00:00Z"}, {"source_id": "a"}, {"scope": scope(market="m")}, {"correction_of": 5},
])
def test_a_row_that_is_not_complete_is_refused(over: dict[str, Any]) -> None:
    assert check_observation(r := row("1.5", "2026-01-06T00:00:00Z")) == r
    assert code(lambda: check_observation(row("1.5", **{"known": "2026-01-06T00:00:00Z", **over}))) == "observation_malformed"


def test_a_changed_value_cannot_keep_the_id_of_its_row() -> None:
    r = row("1.5", "2026-01-06T00:00:00Z")
    assert code(lambda: check_observation({**r, "values": {"price": "1.6"}})) == "observation_malformed"
    assert code(lambda: from_observations([r, r], grants=[], role="oracle")) == "duplicate_id"


def test_near_duplicates_are_the_same_as_in_a_comparison_of_all_pairs() -> None:
    from random import Random

    from dsi_intelligence.datasets.near import runs_of

    r = Random(7)
    base = [[r.choice("abcdefgh") * 3 + str(r.random())[2:4].translate(str.maketrans("0123456789", "qrstuvwxyz")) for _ in range(40)] for _ in range(8)]
    texts = {}
    for n in range(60):
        ws = list(r.choice(base))
        for _ in range(r.randrange(8)):
            ws[r.randrange(len(ws))] = f"w{chr(97 + r.randrange(26))}"
        texts[f"t{n:02}"] = " ".join(ws[: r.randrange(6, 41)])
    runs = {i: runs_of(t) for i, t in texts.items()}
    want = {(a, b) for a in texts for b in texts if a < b and runs[a] != runs[b] and 100 * len(runs[a] & runs[b]) >= 60 * min(len(runs[a]), len(runs[b]))}
    found = {(a, b) for a, b, _ in near_duplicates(texts) if runs[a] != runs[b]}
    # Texts with equal runs stand for each other, so compare the runs and not the IDs.
    assert {frozenset((runs[a], runs[b])) for a, b in found} == {frozenset((runs[a], runs[b])) for a, b in want} and len(want) > 50


def test_the_same_table_with_other_figures_is_a_copy() -> None:
    one, two = ("rate {} cap {} fee {} bonus {} delay {} floor {}".format(*(f"{n + k}.5" for k in range(6))) for n in (1, 40))
    assert [(a, b) for a, b, _ in near_duplicates({"a": one, "b": two})] == [("a", "b")]


def test_a_value_that_looks_like_a_secret_is_refused_and_not_repeated() -> None:
    r = row("AKIA" + "ABCDEFGHIJKLMNOP", "2026-01-06T00:00:00Z")
    with pytest.raises(DsiError) as e:
        check_observation(r)
    assert e.value.code == "secret_like_value" and "AKIA" not in str(e.value)


# Use


def _decision(m: Any, **over: Any) -> dict[str, Any]:
    return decision_for(use_subject(m), **{**LATE, **over})


def _use(ms: list[Any], m: Any, **over: Any) -> Any:
    check = recheck_dataset(m, ms, at=AT, exclusion=NONE, withdrawn=over.pop("withdrawn", []))
    given = {"recheck": check, "decision": _decision(m), "at": AT, "built_by": "builder-1", "simulated": True, **over}
    return approve_use(m, **given)


def test_a_use_needs_a_decision_of_another_person_for_exactly_this_manifest() -> None:
    ms = [passage("a"), passage("b")]
    m, other = build(ms)["manifest"], build(ms[:1])["manifest"]
    permit = _use(ms, m)
    assert permit["authenticated"] is False and permit["subject"]["manifest_digest"] == m["digest"]
    assert code(lambda: _use(ms, m, decision=_decision(other))) == "use_not_approved"
    assert code(lambda: _use(ms, m, decision=_decision(m, outcome="deny"))) == "use_not_approved"
    assert code(lambda: _use(ms, m, decision=_decision(m, expires_at="2026-05-30T00:00:00Z"))) == "use_not_approved"
    assert code(lambda: _use(ms, m, built_by="actor.reviewer")) == "self_review"
    assert code(lambda: _use(ms, m, simulated=False)) == "authentication_required"
    assert code(lambda: _use(ms, m, recheck=None)) == "recheck_missing"
    assert code(lambda: _use(ms, m, recheck=recheck_dataset(other, ms, at=AT, exclusion=NONE, withdrawn=[]))) == "recheck_missing"
    assert code(lambda: recheck_dataset(m, ms, at="2026-05-31T00:00:00Z", exclusion=NONE, withdrawn=[])) == "dataset_input"
    old = recheck_dataset(m, ms, at="2026-06-02T00:00:00Z", exclusion=NONE, withdrawn=[])
    assert old["usable"] and code(lambda: _use(ms, m, recheck=old)) == "recheck_missing"
    assert code(lambda: _use(ms, m, withdrawn=["doc.a"])) == "dataset_not_usable"
    assert code(lambda: _use([], build([])["manifest"])) == "dataset_not_usable"


def test_approval_for_one_purpose_is_none_for_another() -> None:
    ms = [passage("a")]
    research, training = (build(ms, purpose=p)["manifest"] for p in ("research", "training"))
    assert code(lambda: _use(ms, training, decision=_decision(research))) == "use_not_approved"


def test_the_authority_is_asked_for_exactly_this_use() -> None:
    ms, asked = [passage("a")], []
    m = build(ms)["manifest"]

    def authenticate(envelope: Any, request: Any) -> Any:
        asked.append(request)
        return envelope["decision"]

    assert code(lambda: _use(ms, m, simulated=False, authenticate=authenticate, decision={"decision": _decision(m)})) == "authentication_required"
    assert not asked
    assert _use(ms, m, authenticate=authenticate, decision={"decision": _decision(m)})["authenticated"] is False
    assert asked == [{"purpose": "dataset_use", "subject": use_subject(m), "at": AT}]


def test_a_manifest_that_was_right_is_checked_against_the_stores_of_today() -> None:
    ms = [passage(n) for n in "abcdefg"]
    m = build(ms)["manifest"]
    now = [
        {**ms[0], "text": "x", "digest": digest("x")}, {**ms[1], "grant": grant("b", rights={"rag": False})}, {**ms[2], "review_expires_at": AT},
        ms[3], {**ms[4], "known_at": "2026-02-01T00:00:00Z"}, {**ms[5], "grant": grant("f", grant_id="grant-2")},
    ]
    r = recheck_dataset(m, now, at=AT, exclusion=exclusion_list(version="v2", ids=[]), withdrawn=[key("d")])
    assert {x["id"][-1]: x["reason"] for x in r["problems"]} == {
        "a": "changed", "b": "right_not_granted", "c": "review_expired", "d": "withdrawn", "e": "changed", "g": "no_longer_available",
    }
    assert r["usable"] is False
    late = recheck_dataset(m, ms, at=AT, exclusion=exclusion_list(version="v2", digests=[ms[0]["digest"]]), withdrawn=[])
    assert late["problems"] == [{"id": "doc.a", "reason": "evaluation_material"}]


def test_exclusion_of_a_source_alias_invalidates_existing_copies_and_descendants() -> None:
    original = passage("original")
    alias = passage("alias", source_digest=original["source_digest"])
    child = passage("child", depends_on=["doc.alias"])
    current = [original, alias, child]
    manifest = build(current)["manifest"]
    exclusion = exclusion_list(version="v2", ids=[original["source_id"]])
    assert build(current, exclusion=exclusion)["report"]["reasons"] == {"evaluation_material": 3}
    assert recheck_dataset(manifest, current, at=AT, exclusion=exclusion, withdrawn=[])["problems"] == [
        {"id": x["id"], "reason": "evaluation_material"} for x in manifest["items"]
    ]


def test_recheck_refuses_a_passage_now_effective_after_the_frozen_cutoff() -> None:
    original = passage("source")
    manifest = build([original], as_of="2026-03-01T00:00:00Z")["manifest"]
    moved = {**original, "valid_from": "2026-04-01T00:00:00Z"}
    check = recheck_dataset(manifest, [moved], at=AT, exclusion=NONE, withdrawn=[])
    assert check["problems"] == [{"id": "doc.source", "reason": "not_yet_known"}]


# Snapshot


def test_a_snapshot_is_the_same_file_every_time_and_any_change_shows() -> None:
    ms = [passage("a"), *from_observations([row(None, "2026-01-06T00:00:00Z")], grants=[grant("feed")], role="oracle")]
    m = build(ms, purpose="research")["manifest"]
    given = {"at": AT, "built_by": "builder-1", "exclusion": NONE, "withdrawn": [], "simulated": True}
    s = take_snapshot(m, ms, _decision(m), **given)
    assert s == take_snapshot(m, ms[::-1], _decision(m), **given)
    lines = [loads(x) for x in s["data"].splitlines()]
    assert lines[0]["text"] == ms[0]["text"] and lines[1]["values"] == {"price": None} and lines[1]["missing"] == {"price": "feed was down"}
    assert code(lambda: check_snapshot(s["data"], s["receipt"], m)) == "snapshot_not_authenticated", "a simulated approval is no approval"
    check = partial(check_snapshot, simulated=True)
    check(s["data"], s["receipt"], m)
    assert code(lambda: take_snapshot(m, ms, {"decision": _decision(m)}, **{**given, "simulated": False,
                "authenticate": lambda envelope, _: envelope["decision"]})) == "authentication_required"
    spoofed = {**s["receipt"], "permit": {**s["receipt"]["permit"], "authenticated": True}}
    spoofed["digest"] = digest({k: v for k, v in spoofed.items() if k != "digest"})
    assert code(lambda: check_snapshot(s["data"], spoofed, m)) == "snapshot_not_authenticated"
    bare = {k: v for k, v in s["receipt"].items() if k not in ("digest", "permit")}
    assert code(lambda: check(s["data"], {**bare, "digest": digest(bare)}, m)) == "snapshot_receipt_changed"
    assert code(lambda: check(s["data"] + b"{}\n", s["receipt"], m)) == "snapshot_changed"
    assert code(lambda: check(s["data"], {**s["receipt"], "items": 9}, m)) == "snapshot_receipt_changed"
    assert code(lambda: check(s["data"], s["receipt"], build(ms[:1], purpose="research")["manifest"])) == "snapshot_changed"
    assert code(lambda: take_snapshot(m, ms, _decision(m), **{**given, "withdrawn": ["doc.a"]})) == "dataset_not_usable"
    changed = [{**ms[0], "text": "another text"}, ms[1]]
    assert code(lambda: take_snapshot(m, changed, _decision(m), **given)) == "material_changed"


# Withdrawal


def _made(name: str, kind: str, datasets: list[str], parents: list[str] | None = None) -> dict[str, Any]:
    return {"schema": DERIVED_SCHEMA, "id": name, "kind": kind, "datasets": datasets, "parents": parents or []}


def test_a_withdrawal_ends_every_dataset_and_everything_made_from_it() -> None:
    one = build([passage("a"), passage("b")], split=SHARES)["manifest"]
    two = build([passage("b")], split=SHARES, version=2, previous=one)["manifest"]
    made = [
        _made("index.one", "embedding-index", [one["digest"]]), _made("index.two", "embedding-index", [two["digest"]]),
        _made("result.last", "evaluation-result", [], ["adapter.mid"]), _made("adapter.mid", "adapter", [two["digest"]], ["index.one"]),
        _made("report.lost", "report", ["f" * 64]),
    ]
    r = dataset_impact([one, two], made, [key("a")])
    assert [(d["version"], d["items"]) for d in r["datasets"]] == [(1, ["doc.a"])]
    assert [(a["id"], a["action"]) for a in r["artifacts"]] == [
        ("adapter.mid", "purge"), ("index.one", "purge"), ("report.lost", "stale"), ("result.last", "stale"),
    ]
    assert r["unknown"] == ["f" * 64] and dataset_impact([one, two], made[:4], ["doc.none"])["artifacts"] == []


def test_a_record_that_only_depends_on_a_withdrawn_one_counts_when_the_materials_are_given() -> None:
    child = passage("b")
    m = build([child])["manifest"]
    ms = [passage("a"), {**child, "depends_on": ["doc.a"]}]
    assert dataset_impact([m], [], ["doc.a"])["datasets"] == [] and dataset_impact([m], [], ["doc.a"], ms)["datasets"][0]["items"] == ["doc.b"]


@pytest.mark.parametrize("over", [{"kind": "model"}, {"datasets": []}, {"datasets": ["x"]}, {"id": "A"}, {"parents": None}, {"extra": 1}])
def test_a_malformed_artifact_is_refused(over: dict[str, Any]) -> None:
    good = _made("index.one", "embedding-index", ["f" * 64])
    assert set(ON_WITHDRAWAL.values()) == {"purge", "stale"}
    assert code(lambda: dataset_impact([], [{**good, **over}], [])) == "derived_malformed" and code(lambda: dataset_impact([], [good, good], [])) == "duplicate_id"


def test_overlap_names_what_two_datasets_share() -> None:
    a = build([passage("a"), passage("b", family="f"), passage("c")])["manifest"]
    b = build([passage("d", family="f"), passage("e", source="c"), passage("g")])["manifest"]
    r = overlap(a, b)
    assert r["separate"] is False and r["shared"] == {"family": 1, "source": 1, "source_digest": 1} and r["items"] == [["doc.b", "doc.c"], ["doc.d", "doc.e"]]
    assert overlap(a, build([passage("x")])["manifest"])["separate"] is True and r["near_duplicates"] == "not_compared"


def test_current_exclusion_generation_is_required_even_without_new_matches():
    ms = [passage("renamed")]
    manifest = build(ms)["manifest"]
    updated = exclusion_list(version="new")
    found = recheck_dataset(manifest, ms, at=AT, exclusion=updated, withdrawn=[])
    assert not found["usable"] and found["problems"] == [{"id": None, "reason": "exclusion_changed"}]


def test_source_object_denial_follows_renamed_excerpts_and_derivations():
    stored = passage("renamed")
    dependent = passage("derived", depends_on=[stored["id"]])
    exclusion = exclusion_list(version="object-only", digests=[stored["source_digest"]])
    result = build([stored, dependent], exclusion=exclusion)
    assert result["manifest"]["items"] == []
    assert result["report"]["reasons"] == {"evaluation_material": 2}
