"""Releases, notices, revocation and the store. Translated from the legacy tests of the release module."""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from knowledge.knowledge_support import (
    HOUR,
    T0,
    THREE,
    USE,
    Channel,
    admit_all,
    admit_one,
    code,
    decision_for,
    family,
    framing_for,
    grant_for,
    import_members,
    iso,
    key,
    killed_writer,
    make_zip,
    raw_public,
    reasons,
    texts,
)

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.lock import store_lock
from dsi_intelligence.intake.importer import list_candidates, resolve_citation
from dsi_intelligence.knowledge.release.envelope import TYPES, open_envelope, seal_envelope
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.knowledge.release.record import admission_subject
from dsi_intelligence.knowledge.release.wire import build_notice, build_release, outdated


def revoked(record_id: str, reason: str = "incorrect") -> dict[str, Any]:
    return {"records": [{"record_id": record_id, "reason_code": reason}]}


def test_a_valid_release_serves_text_with_a_citation_that_resolves(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, _ = ch.ready(THREE)
    v = store.view(**USE)
    assert len(v["passages"]) == 3 and v["release"]["generation"] == 1
    for p in v["passages"]:
        assert p["citation"]["kind"] == "document" and resolve_citation(ch.intake, p["citation"]) == p["text"]
        assert not {"repo", "commit", "path", "start_line"} & set(p["citation"])


def test_no_text_without_a_release_a_notice_or_a_valid_signature(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.open(), admit_all(ch.intake, THREE)
    assert code(lambda: store.view(**USE)) == "notice_missing"
    assert code(lambda: store.activate(**ch.release(records, keep=False))) == "notice_missing"
    store.apply_notice(ch.notice())
    assert code(lambda: store.view(**USE)) == "no_release"
    r = ch.release(records)
    e = json.loads(r["envelope"])
    sig = bytearray(base64.urlsafe_b64decode(e["signature"]["sig"] + "=="))
    sig[0] ^= 1
    e["signature"]["sig"] = base64.urlsafe_b64encode(sig).rstrip(b"=").decode()
    assert code(lambda: store.activate(envelope=json.dumps(e).encode(), objects=r["objects"])) == "signature_invalid"
    assert code(lambda: store.view(**USE)) == "no_release"


def test_unknown_revoked_expired_wrongly_used_and_weak_keys_are_refused(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    data, k = ch.notice(), ch.keyring["test-key"]

    def go(**change: Any) -> str | None:
        return code(lambda: open_envelope(data, keyring={"test-key": {**k, **change}}, type=TYPES["notice"], at=ch.time))

    assert go() is None
    assert code(lambda: open_envelope(data, keyring={}, type=TYPES["notice"], at=ch.time)) == "key_unknown"
    assert go(status="revoked") == "key_not_usable" and go(identity="sync") == "key_wrong_identity"
    assert go(not_after="2026-01-02T00:00:00Z") == "key_outside_window"
    weak = [
        "00" * 32, f"01{'00' * 31}", f"{'00' * 31}80", f"ec{'ff' * 30}7f", "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05",
        "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac03fa", f"ee{'ff' * 30}7f",
    ]
    for y in weak:
        assert go(public_key=base64.urlsafe_b64encode(bytes.fromhex(y)).rstrip(b"=").decode()) == "key_weak", y
    assert code(lambda: open_envelope(data, keyring=ch.keyring, type=TYPES["manifest"], at=ch.time)) == "envelope_wrong_type"


def test_a_changed_byte_in_any_stored_file_stops_all_text(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, _ = ch.ready(THREE)
    files = [f for f in (ch.base / "release").rglob("*") if f.is_file() and f.suffix != ".lockdb"]
    assert len(files) == 5
    for f in files:
        good = f.read_bytes()
        bad = bytearray(good)
        bad[len(bad) // 2] ^= 1
        f.write_bytes(bad)
        with pytest.raises(DsiError):
            store.view(**USE)
        f.write_bytes(good)
        assert len(texts(store)) == 3


def test_admission_needs_a_licence_a_grant_for_this_source_and_an_independent_reviewer(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    admit_all(ch.intake, THREE[:1])
    [c] = list_candidates(ch.intake)

    def go(*, grant: Any = None, decision: Any = None, subject: Any = None, **o: Any) -> str | None:
        g, f = grant_for(**{"source_id": c["citation"]["source_id"], **(grant or {})}), framing_for()
        about = subject or admission_subject(candidate=c, grant=g, framing=f)
        return code(lambda: admit_one(ch.intake, c, grant=g, framing=f, decision=decision_for(about, **(decision or {})), **o))

    assert go() is None
    for licence in (None, "", "unknown"):
        assert go(grant={"licence": licence}) == "licence_missing"
    assert go(grant={"source_id": f"src_{'0' * 32}"}) == "grant_for_other_source"
    assert go(grant={"reviewer": " Rights-Owner"}) == "self_review"
    assert go(grant={"expires_at": "2026-01-02T00:00:00Z"}) == "grant_not_in_force"
    assert go(decision={"decided_by": {"id": "synthetic-exporter", "role": "human-owner", "kind": "human"}}) == "self_review"
    assert go(decision={"decided_by": {"id": "actor.model", "role": "security-reviewer", "kind": "model"}}) == "not_admitted"
    assert go(decision={"outcome": "deny"}) == "not_admitted" and go(subject={"other": True}) == "not_admitted"
    assert go(exclusion=None) == "evaluation_material"
    assert go(exclusion=exclusion_list(version="1", ids=[c["candidate_id"]])) == "evaluation_material"


def test_object_text_and_passage_digests_are_not_interchangeable(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    admit_all(ch.intake, [{"path": "a.md", "data": "\ufeffLine one\r\nLine two"}])
    [c] = list_candidates(ch.intake)
    obj, text = c["citation"]["object_digest"], c["citation"]["text_digest"]
    assert obj != text
    same = {"current": lambda x: x}
    assert code(lambda: admit_one(ch.intake, {**c, "passage_digest": obj}, **same)) == "passage_digest_mismatch"
    swapped = {**c, "citation": {**c["citation"], "object_digest": text, "text_digest": obj}}
    assert code(lambda: admit_one(ch.intake, swapped, **same)) == "citation_does_not_resolve"
    assert code(lambda: admit_one(ch.intake, {**c, "source_state": "verified"})) == "candidate_not_current"


def test_revoking_a_parent_removes_every_descendant_and_nothing_else(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    records, a, _, _ = family(ch)
    store = ch.start(records)
    ch.revoke(store, revoked(a["record_id"]))
    assert texts(store) == ["Unrelated text about liquidation."]
    assert reasons(store) == ["revoked", "revoked"] and len(store.revoked()) == 2
    assert code(lambda: store.activate(**ch.release(records, keep=False))) == "release_contains_revoked"


def test_a_source_is_revoked_as_a_whole(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    source = json.loads(records[0]["data"]["citation"])["source_id"]
    ch.revoke(store, {"sources": [{"source_id": source, "reason_code": "rights-withdrawn"}]}, records=records)
    assert len(texts(store)) == 2


def test_a_revocation_during_a_query_is_seen_before_the_answer_is_shown(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    view = store.view(**USE)
    ids = [p["id"] for p in view["passages"]]
    assert store.recheck(view, ids) == {"same_state": True, "live": ids}
    ch.revoke(store, revoked(records[0]["record_id"], "poisoned"))
    r = store.recheck(view, ids)
    assert r["same_state"] is False and r["live"] == [i for i in ids if i != records[0]["record_id"]]


def test_recheck_refuses_changed_parent_rights_even_with_the_same_passage_text(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    records, parent, child, unrelated = family(ch)
    store = ch.start(records)
    before = store.view(**USE)
    ids = [r["record_id"] for r in (parent, child, unrelated)]
    revised = deepcopy(records)
    changed = next(r for r in revised if r["record_id"] == ids[0])
    grant = json.loads(changed["data"]["grant"])
    grant["expires_at"] = "2026-02-02T00:00:00Z"
    changed["data"]["grant"] = canonical(grant)
    store.activate(**ch.release(revised))
    reopened = ch.open()
    assert texts(reopened) == texts(store) and len(texts(reopened)) == 3
    assert reopened.recheck(before, ids) == {"same_state": False, "live": [ids[-1]]}


def test_signed_descendants_inherit_the_restrictive_parent_classification(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    rows = [
        {**THREE[0], "access_class": "restricted"},
        {**THREE[1], "access_class": "public"},
        {**THREE[2], "access_class": "public"},
        {"path": "grandchild.md", "data": "Derived summary.", "access_class": "public"},
    ]
    records = admit_all(ch.intake, rows)
    parent, child, unrelated, summary = [next(r for r in records if r["data"]["text"] == row["data"]) for row in rows]
    child["depends_on"] = [parent["record_id"]]
    summary["depends_on"] = [child["record_id"]]
    view = ch.start(records).view(**USE)
    classes = {p["id"]: p["access_class"] for p in view["passages"]}
    assert classes == {parent["record_id"]: "restricted", child["record_id"]: "restricted", summary["record_id"]: "restricted", unrelated["record_id"]: "public"}


def test_older_equivocating_and_expired_releases_and_notices_are_refused(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    old = ch.release(records, generation=1, previous=None, keep=False)
    first = ch.seal("notice", ch.last_notice["notice"])  # type: ignore[index]
    store.activate(**ch.release(records[:2]))
    assert len(texts(store)) == 2
    assert code(lambda: store.activate(**old)) == "release_rollback"
    assert code(lambda: store.activate(**ch.release(records, generation=2, previous=None, keep=False))) == "release_equivocation"
    ch.revoke(store, {})
    assert code(lambda: store.apply_notice(first)) == "notice_rollback"
    ch.time += 48 * HOUR
    assert code(lambda: store.view(**USE)) == "notice_expired"
    ch.time += 240 * HOUR
    store.apply_notice(ch.notice())
    assert code(lambda: store.view(**USE)) == "manifest_expired"


def test_a_notice_may_not_drop_an_entry_or_skip_its_chain(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    ch.revoke(store, revoked(records[0]["record_id"]))
    last = ch.last_notice
    assert last

    def go(**over: Any) -> str | None:
        return code(lambda: store.apply_notice(ch.seal("notice", {**last["notice"], "sequence": 3, "previous_notice_sha256": last["sha256"], **over})))

    assert go(revoked_records=[]) == "notice_drops_entry"
    assert go(previous_notice_sha256="0" * 64) == "notice_chain_mismatch"
    assert go(sequence=2) == "notice_equivocation"


def test_a_revoked_generation_rolls_back_only_to_a_named_stored_target(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    first = ch.last
    store.activate(**ch.release(records[:1]))
    assert ch.revoke(store, {"generations": [{"generation": 2, "reason_code": "poisoned"}]}, rollback_to=first)["rolled_back"] is True
    assert len(texts(store)) == 3
    assert store.apply_notice(ch.notice({"generations": [{"generation": 1, "reason_code": "poisoned"}]}))["active"] is None
    assert code(lambda: store.view(**USE)) == "no_release"


def test_a_store_from_before_a_revocation_refuses_until_the_current_notice_is_applied_again(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    folder, backup = ch.base / "release", ch.base / "backup"
    shutil.copytree(folder, backup)
    ch.time += HOUR
    current = ch.notice(revoked(records[0]["record_id"], "poisoned"))
    store.apply_notice(current)
    shutil.rmtree(folder)
    shutil.copytree(backup, folder)
    restored = ch.open()
    assert code(lambda: restored.view(**USE)) == "stale_revocation_state"
    restored.apply_notice(current)
    assert len(texts(restored)) == 2
    shutil.rmtree(ch.base / "mark")
    assert code(lambda: ch.open().view(**USE)) == "watermark_missing"
    assert code(lambda: ch.open(watermark=folder / "mark.json")) == "watermark_inside_store"


def test_an_interrupted_activation_leaves_the_earlier_release_in_use(tmp_path: Path) -> None:
    stop: list[str] = []

    def faults(stage: str) -> None:
        if stage in stop:
            raise RuntimeError("crash")

    ch = Channel(tmp_path, faults=faults)
    store, records = ch.ready(THREE)
    after = ch.release(records[:1])
    for stage in ("staged", "promoted"):
        stop[:] = [stage]
        with pytest.raises(RuntimeError, match="crash"):
            store.activate(**after)
        assert len(texts(store)) == 3
    stop.clear()
    store.activate(**after)
    assert len(texts(store)) == 1


def test_missing_extra_and_swapped_objects_refuse_a_release(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    r = ch.release(records[:2])
    [(k1, v1), (k2, v2)] = r["objects"].items()
    assert code(lambda: store.activate(envelope=r["envelope"], objects={k1: v1})) == "object_unlisted"
    assert code(lambda: store.activate(envelope=r["envelope"], objects={k1: v1, k2: v2, "0" * 64: b"x"})) == "object_unlisted"
    assert code(lambda: store.activate(envelope=r["envelope"], objects={k1: v2, k2: v1})) == "object_digest_mismatch"
    assert len(texts(store)) == 3


def test_a_grant_is_bound_to_its_use_purpose_audience_and_dates(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, _ = ch.ready([
        {"path": "a.md", "data": "Quotable, no vectors.", "grant": {"rights": {"embedding": False}}},
        {"path": "b.md", "data": "Short grant.", "grant": {"expires_at": "2026-02-01T12:00:00Z"}},
    ])
    assert len(texts(store)) == 2 and texts(store, use="embedding") == ["Short grant."]
    assert reasons(store, use="training") == ["right_not_granted"] * 2
    assert reasons(store, purpose="marketing") == ["purpose_not_granted"] * 2
    assert texts(store, audience="public") == []
    ch.time += 13 * HOUR
    assert texts(store) == ["Quotable, no vectors."]


def test_parent_review_and_use_rights_apply_to_all_signed_descendants(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    records = admit_all(ch.intake, [
        {**THREE[0], "grant": {"rights": {"embedding": False}}, "framing": {"review_expires_at": "2026-02-01T01:00:00Z"}},
        *THREE[1:],
        {"path": "d.md", "data": "Grandchild text derived from the child."},
        {"path": "e.md", "data": "Future text.", "framing": {"valid_from": "2026-02-02T00:00:00Z"}},
    ])
    by_text = {r["data"]["text"]: r for r in records}
    parent, child, unrelated = (by_text[x["data"]] for x in THREE)
    grandchild = by_text["Grandchild text derived from the child."]
    child["depends_on"] = [parent["record_id"]]
    grandchild["depends_on"] = [child["record_id"]]
    store = ch.start(records)
    before = store.view(**USE)
    assert {p["id"] for p in before["passages"]} == {x["record_id"] for x in records if x["data"]["text"] != "Future text."}
    assert texts(store, use="embedding") == [unrelated["data"]["text"]]
    assert reasons(store, use="embedding").count("dependency_unavailable") == 2

    ch.time += HOUR
    reopened = ch.open()
    ids = [r["record_id"] for r in records]
    assert reopened.recheck(before, ids)["live"] == [unrelated["record_id"]]
    assert texts(reopened) == [unrelated["data"]["text"]]
    assert sorted(reasons(reopened)) == ["dependency_unavailable", "dependency_unavailable", "not_yet_valid", "review_expired"]


def test_evaluation_material_and_what_derives_from_it_are_never_served(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    records, a, _, _ = family(ch)
    ch.start(records)
    assert texts(ch.open(exclusion=exclusion_list(version="2", ids=[a["record_id"]]))) == ["Unrelated text about liquidation."]
    assert texts(ch.open(exclusion=None)) == []

    class Broken:
        def is_excluded(self, _record: object) -> bool:
            raise RuntimeError("x")

    assert texts(ch.open(exclusion=Broken())) == []


def test_source_exclusion_hides_exact_copies_under_other_source_ids(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    content = "Synthetic duplicate passage about a reserve."
    control = THREE[2]
    store, records = ch.ready([{"path": "original.md", "data": content}, {"path": "alias.md", "data": content}, control])
    assert len(records) == 3 and texts(store).count(content) == 2
    restricted = ch.open(exclusion=exclusion_list(version="2", ids=[key("original.md")]))
    assert texts(restricted) == [control["data"]]
    assert reasons(restricted) == ["evaluation_material", "evaluation_material"]


def test_a_release_cannot_be_built_with_a_dangling_dependency_or_an_altered_record(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    records, _, b, _ = family(ch)
    assert code(lambda: ch.release([b])) == "release_dangling_dependency"
    r = deepcopy(records[0])
    r["data"]["text"] += "!"
    assert code(lambda: ch.release([r])) == "record_malformed"


def test_a_withdrawal_reaches_everything_derived_also_when_it_arrives_late() -> None:
    m = create_impact_map()

    def reg(id: str, kind: str, *parents: str) -> str:
        return m.register(id=id, kind=kind, parents=list(parents))

    reg("chunk1", "chunk", "doc.a")
    reg("vec1", "embedding", "chunk1")
    reg("cache1", "cache", "vec1", "doc.b")
    reg("mem1", "memory", "doc.a")
    reg("plan1", "plan", "mem1")
    reg("answer2", "answer", "doc.b")
    assert m.withdraw(["doc.a"]) == {"purge": ["cache1", "chunk1", "vec1"], "invalidate": ["mem1"], "stale": ["plan1"]}
    assert m.is_live("answer2") and not m.is_live("vec1") and not m.is_live("never-registered")
    assert reg("late", "draft", "doc.a") == "stale" and reg("later", "answer", "mem1") == "stale"
    s = m.snapshot()
    assert create_impact_map(s).register(id="x", kind="memory", parents=["doc.a"]) == "invalidate"
    assert code(lambda: create_impact_map({**s, "withdrawn": []})) == "impact_map_corrupt"


def test_direct_artifact_withdrawal_is_durable_and_includes_late_registration() -> None:
    impact = create_impact_map()
    impact.register(id="index", kind="embedding", parents=["source"])
    impact.register(id="cache", kind="cache", parents=["index"])
    impact.register(id="other", kind="cache", parents=["source"])
    roots = ["index", "late"]
    assert impact.affected(roots) == ["cache", "index"]
    assert impact.withdraw(roots)["purge"] == ["cache", "index"]
    snapshot = impact.snapshot()
    for artifact in snapshot["artifacts"]:
        if artifact["id"] == "index":
            artifact["status"] = "live"  # Older snapshots marked only the descendants of a withdrawn artifact.
    snapshot["digest"] = digest({**snapshot, "digest": None})
    restored = create_impact_map(snapshot)
    assert restored.register(id="late", kind="embedding", parents=["source"]) == "purge"
    assert restored.register(id="answer", kind="answer", parents=["late"]) == "stale"
    assert {x: restored.is_live(x) for x in ("cache", "index", "late", "other")} == {"cache": False, "index": False, "late": False, "other": True}


def test_the_same_records_always_give_the_same_release_bytes(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    records = admit_all(ch.intake, THREE)

    def go(rs: list[Any]) -> tuple[str, list[str]]:
        r = build_release(
            simulated=True, channel="synthetic", generation=1, records=rs, created_at=iso(ch.time), expires_at=iso(ch.time + HOUR), release_id="rel_same")
        return digest(r["manifest"]), sorted(r["objects"])

    assert go(records) == go(records[::-1])


# Cases from the independent review of the legacy module.


def test_revoking_an_archive_or_a_parent_document_reaches_what_came_from_it(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready([
        {"path": "z.zip", "data": make_zip({"one.md": "Zip one.", "two.md": "Zip two."})}, {"path": "parent.md", "data": "Parent."},
        {"path": "kid.md", "data": "Kid.", "parent_key": key("parent.md")}, {"path": "other.md", "data": "Other."},
    ])
    ch.revoke(store, {"sources": [{"source_id": key("z.zip"), "reason_code": "rights-withdrawn"}]}, records=records)
    assert texts(store) == ["Kid.", "Other.", "Parent."]
    ch.revoke(store, {"sources": [{"source_id": key("parent.md"), "reason_code": "incorrect"}]}, records=records)
    assert texts(store) == ["Other."]
    add = {"sources": [{"source_id": key("x"), "reason_code": "other"}]}
    assert code(lambda: build_notice(channel="synthetic", issued_at=iso(ch.time), expires_at=iso(ch.time + HOUR), add=add)) == "revocation_needs_records"


def test_a_revoked_generation_withdraws_its_records_and_descendants_stay_withdrawn(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    records, a, b, c = family(ch)
    store = ch.start(records)
    ch.revoke(store, revoked(a["record_id"]))
    store.activate(**ch.release([c]))
    pair = sorted([a["record_id"], b["record_id"]])
    assert store.revoked() == pair
    ch.revoke(store, {"generations": [{"generation": 2, "reason_code": "poisoned"}]})
    assert store.revoked() == sorted(r["record_id"] for r in records)
    store.activate(**ch.release([c]))
    assert store.revoked() == pair


def test_the_impact_map_marks_a_grandchild_that_was_registered_before_its_parent() -> None:
    m = create_impact_map()
    m.withdraw(["doc.a"])
    m.register(id="answer", kind="answer", parents=["memory"])
    assert m.is_live("answer")
    m.register(id="memory", kind="memory", parents=["doc.a"])
    assert not m.is_live("answer")
    m.reinstate(["doc.a"])
    assert not m.is_live("memory")
    m.register(id="new", kind="answer", parents=["doc.a"])
    assert m.is_live("new")


def test_an_exclusion_of_a_candidate_or_an_archive_holds_at_admission_and_at_every_view(tmp_path: Path) -> None:
    archive = {"path": "z.zip", "data": make_zip({"one.md": "Zip one."})}
    ch = Channel(tmp_path / "one")
    _, records = ch.ready([archive, {"path": "other.md", "data": "Other."}])
    candidate = next(r for r in records if r["data"]["text"] == "Zip one.")["provenance"]["candidate_id"]
    for x in (candidate, key("z.zip")):
        assert texts(ch.open(exclusion=exclusion_list(version="1", ids=[x]))) == ["Other."]
    held = exclusion_list(version="1", ids=[key("z.zip")])
    assert code(lambda: admit_all(Channel(tmp_path / "two").intake, [archive], exclusion=held)) == "evaluation_material"
    names = ("holdout/answers.md", "docs/answers/f.md", "x/answer_key.md", "x/answer-keys/h.md", "x/evaluation-set/a.md")
    packed = [{"path": "a.zip", "data": make_zip({n: "THE ANSWER"})} for n in names]
    for i, answer in enumerate([*({"path": n, "data": "THE ANSWER"} for n in names), *packed]):
        assert code(lambda a=answer, i=i: admit_all(Channel(tmp_path / f"answer-{i}").intake, [a])) == "evaluation_material", answer


def test_restoring_only_the_store_never_brings_back_an_older_release(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    folder, backup = ch.base / "release", ch.base / "backup"
    shutil.copytree(folder, backup)
    store.activate(**ch.release(records[:1]))
    shutil.rmtree(folder)
    shutil.copytree(backup, folder)
    assert code(lambda: ch.open().view(**USE)) == "generation_missing"


def test_a_passage_that_was_withheld_after_listing_is_refused_and_its_record_is_reported(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    member = {"path": "a.md", "data": "Now withheld."}
    [record] = admit_all(ch.intake, [member])
    [c] = list_candidates(ch.intake)
    assert outdated([record], [c]) == [] and record["data"]["access_class"] == "programme-internal"
    import_members(ch.intake, [{**member, "access_class": "withheld"}], id="syn-2", at="2026-01-12T00:00:00Z")
    assert code(lambda: admit_one(ch.intake, c, at=iso(ch.time))) == "candidate_not_current"
    assert [x["record_id"] for x in outdated([record], list_candidates(ch.intake))] == [record["record_id"]]


def test_a_revocation_can_be_applied_after_the_old_key_was_revoked_after_damage_and_after_a_kill(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    good = ch.seal("notice", ch.last_notice["notice"])  # type: ignore[index]
    file = ch.base / "release" / "notices" / f"{ch.last_notice['sha256']}.json"  # type: ignore[index]
    file.write_text("damaged")
    with pytest.raises(DsiError):
        store.view(**USE)
    store.apply_notice(good)
    assert len(texts(store)) == 3
    killed_writer(ch.base / "release" / "writer.lockdb")
    fresh = Ed25519PrivateKey.generate()
    ch.keyring["new-key"] = {**ch.keyring["test-key"], "public_key": raw_public(fresh)}
    ch.keyring["test-key"]["status"] = "revoked"
    ch.signer = {"key_id": "new-key", "sign": fresh.sign}
    ch.revoke(store, revoked(records[0]["record_id"], "compromised-key"))
    assert store.revoked() == [records[0]["record_id"]]
    assert code(lambda: store.view(**USE)) == "key_not_usable"
    store.activate(**ch.release(records[1:]))
    assert len(texts(store)) == 2


_OTHER = """
import sys
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.lock import store_lock
try:
    with store_lock(sys.argv[1]):
        print("in")
except DsiError as e:
    print(e.code)
"""


def test_a_running_writer_keeps_its_lock_against_this_process_and_another_one(tmp_path: Path) -> None:
    lock = tmp_path / "x.lockdb"

    def other() -> str:
        return subprocess.run([sys.executable, "-c", _OTHER, str(lock)], capture_output=True, text=True, check=True).stdout.strip()

    def take() -> None:
        with store_lock(lock):
            pass

    with store_lock(lock):
        assert code(take) == "store_locked" and other() == "store_locked"
    assert other() == "in"
    take()
    with pytest.raises(RuntimeError, match="x"), store_lock(lock):
        raise RuntimeError("x")
    take()
    lock.write_text("not a lock " * 200)
    assert code(take) == "store_lock_damaged"


_WRITER = """
import sys, time
from pathlib import Path
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.lock import store_lock
d, end, n = Path(sys.argv[1]), time.monotonic() + 0.7, 0
while time.monotonic() < end:
    try:
        with store_lock(d / "x.lockdb"):
            (d / "inside").touch(exist_ok=False)
            (d / "inside").unlink()
            n += 1
    except DsiError as e:
        assert e.code == "store_locked"
print(n)
"""


def test_many_writers_never_overlap(tmp_path: Path) -> None:
    running = [subprocess.Popen([sys.executable, "-c", _WRITER, str(tmp_path)], stdout=subprocess.PIPE, text=True) for _ in range(3)]
    out = [p.communicate(timeout=60)[0].strip() for p in running]
    assert all(re.fullmatch(r"\d+", x) for x in out), out
    assert sum(map(int, out)) > 10


def test_an_emoji_at_the_cut_and_source_code_about_surrogates_do_not_break_a_release(tmp_path: Path) -> None:
    data = [f"{'a' * 199}\U0001f600 tail", 'if (x === "\\ud83d") return;']
    store, records = Channel(tmp_path).ready([{"path": f"{i}.md", "data": d} for i, d in enumerate(data)])
    assert texts(store) == sorted(data)
    assert sorted(r["evidence"][0]["quote"] for r in records)[0] == "a" * 199


# Cases from the second independent review of the legacy module.


def test_a_record_with_an_outdated_label_is_reported_and_only_that_version_is_revoked(tmp_path: Path) -> None:
    member = {"path": "a.md", "data": "Labelled text."}
    ch = Channel(tmp_path)
    store, records = ch.ready([member, {"path": "p.md", "data": "Parent."}])
    r = next(x for x in records if x["data"]["text"] == "Labelled text.")
    days = iter(range(12, 28))

    def relabel(**o: Any) -> list[Any]:
        n = next(days)
        import_members(ch.intake, [{**member, **o}], id=f"syn-l{n}", at=f"2026-01-{n}T00:00:00Z")
        return outdated([r], list_candidates(ch.intake))

    for o in ({"access_class": "restricted"}, {"eval_holdout": True}, {"source_state": "rejected"}, {"parent_key": key("p.md")}):
        assert relabel(**o)[0]["digest"].startswith("sha256:"), o
    assert relabel() == []
    ch.revoke(store, {"records": relabel(source_state="rejected")})
    assert texts(store) == ["Parent."] and store.revoked() == [r["record_id"]]
    again = admit_all(ch.intake, [{**member, "source_state": "rejected"}], export_id="syn-again")
    again = [x for x in again if x["record_id"] == r["record_id"]]
    assert len(again) == 1
    store.activate(**ch.release(again))
    assert texts(store) == ["Labelled text."] and store.revoked() == []


def test_an_expired_notice_and_a_damaged_object_are_repaired_by_the_same_signed_files(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    folder, last = ch.base / "release", ch.last_notice
    assert last
    first, file = ch.seal("notice", last["notice"]), folder / "notices" / f"{last['sha256']}.json"
    again = ch.release(records, generation=1, previous=None)
    [generation] = (folder / "generations").iterdir()
    next((generation / "objects").iterdir()).write_text("damaged")
    with pytest.raises(DsiError):
        store.view(**USE)
    store.activate(**again)
    assert len(texts(store)) == 3
    ch.time += 72 * HOUR
    file.write_text("damaged")
    assert code(lambda: store.apply_notice(ch.notice({}, previous=ch.last_notice))) == "envelope_malformed"
    store.apply_notice(first)
    ch.revoke(store, revoked(records[0]["record_id"]))
    assert store.revoked() == [records[0]["record_id"]]
    store.activate(**ch.release(records[1:], generation=2))
    shutil.rmtree(generation)
    assert code(store.revoked) == "generation_missing"


def test_revoking_an_unknown_source_is_refused_and_a_repeated_parent_registers_twice(tmp_path: Path) -> None:
    _, records = Channel(tmp_path).ready(THREE)
    add = {"sources": [{"source_id": key("nowhere"), "reason_code": "other"}]}
    given = {"channel": "synthetic", "issued_at": iso(T0), "expires_at": iso(T0 + HOUR), "records": records, "add": add}
    assert code(lambda: build_notice(**given)) == "revocation_matches_nothing"
    m = create_impact_map()
    for _ in range(2):
        m.register(id="x", kind="answer", parents=["p", "p"])
    assert m.is_live("x")


def test_the_signed_files_of_any_earlier_generation_repair_it_and_change_nothing_else(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    first = ch.release(records, generation=1, previous=None)
    [old] = (ch.base / "release" / "generations").iterdir()
    ch.revoke(store, revoked(records[0]["record_id"]))
    store.activate(**ch.release(records[1:], generation=2))
    before = store.status()
    ch.time += 1
    shutil.rmtree(old)
    assert store.activate(**first)["repaired"] is True
    assert store.status() == before and store.revoked() == [records[0]["record_id"]]
    assert code(lambda: store.activate(**first)) == "release_rollback"


def test_a_repair_with_a_wrong_signature_is_replaced_by_the_correct_file(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    store, records = ch.ready(THREE)
    first = ch.release(records, generation=1, previous=None)
    [old] = (ch.base / "release" / "generations").iterdir()
    manifest = json.loads(base64.urlsafe_b64decode(json.loads(first["envelope"])["payload"] + "=="))
    store.activate(**ch.release(records[1:], generation=2))
    shutil.rmtree(old)
    forged = seal_envelope(type=TYPES["manifest"], payload=manifest, key_id="test-key", sign=lambda _: bytes(64))
    store.activate(envelope=forged, objects=first["objects"])
    assert store.activate(**first)["repaired"] is True
    assert (old / "envelope.json").read_bytes() == first["envelope"]


def test_an_authenticator_proves_who_decided_and_registered_names_catch_a_second_spelling(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    admit_all(ch.intake, THREE[:1])
    [c] = list_candidates(ch.intake)
    grant, framing = grant_for(c["citation"]["source_id"]), framing_for()
    subject = admission_subject(candidate=c, grant=grant, framing=framing)
    decision, seen = decision_for(subject), []

    def go(**o: Any) -> str | None:
        return code(lambda: admit_one(ch.intake, c, grant=grant, framing=framing, **{"decision": decision, **o}))

    def authenticate(envelope: Any, context: Any) -> Any:
        seen.append(context)
        if envelope.get("proof") is not True:
            raise DsiError("refused", "signature_invalid")
        return envelope["decision"]

    assert go(authenticate=authenticate) == "signature_invalid"
    assert go(authenticate=authenticate, decision={"proof": True, "decision": decision}) is None
    assert seen[-1] == {"purpose": "knowledge_admit", "at": "2026-02-01T00:00:00Z", "subject": subject}
    exporter, owner, reviewer = c["exported_by"], grant["granted_by"], grant["reviewer"]
    ids = {decision["decided_by"]["id"]: "p.reviewer", exporter: "p.exporter", owner: "p.owner", reviewer: "p.rights"}
    assert go(principal=ids.get) is None
    for name in (exporter, owner):
        assert go(principal={**ids, name: "p.reviewer"}.get) == "self_review"
    assert go(principal=lambda _: None) == "person_not_registered"
    assert go(principal={**ids, reviewer: "p.exporter"}.get) == "self_review", "the exporter checked the rights"
    assert go(principal={**ids, reviewer: None}.get) == "person_not_registered"


def test_a_revocation_with_a_misspelled_field_is_not_signed_as_an_empty_notice(tmp_path: Path) -> None:
    ch, entry = Channel(tmp_path), {"record_id": "doc.x", "reason_code": "incorrect"}
    bad: list[Any] = [
        {"revoked_records": [entry]}, {"records": entry}, {"records": [{"id": "doc.x", "reason_code": "incorrect"}]},
        {"records": [{"record_id": "doc.x", "reason": "incorrect"}]}, {"sources": [{"source": "src_x", "reason_code": "incorrect"}]},
    ]
    for add in bad:
        assert code(lambda add=add: ch.notice(add)) == "revocation_malformed", add
    given = {"channel": "synthetic", "issued_at": iso(ch.time), "expires_at": iso(ch.time + HOUR)}
    assert code(lambda: build_notice(**given, add=None)) == "revocation_malformed"


def test_a_notice_needs_text_for_each_id_and_digest_and_takes_no_unknown_argument(tmp_path: Path) -> None:
    ch, sha = Channel(tmp_path / "one"), f"sha256:{'a' * 64}"

    def one(**o: Any) -> str | None:
        return code(lambda: ch.notice({"records": [{"record_id": "doc.x", "reason_code": "incorrect", **o}]}))

    for o in ({"record_id": None}, {"record_id": ["doc.x"]}, {"record_id": True}, {"digest": [sha]}):
        assert one(**o) == "notice_malformed", o
    assert one(digest=sha) is None
    _, records = Channel(tmp_path / "two").ready(THREE)
    assert code(lambda: ch.notice(revoked("doc.typo"), records=records)) == "revocation_matches_nothing"
    assert code(lambda: ch.notice(revoked(records[0]["record_id"]), records=records)) is None
    assert code(lambda: ch.notice({}, adds={"records": []})) == "revocation_malformed"
    assert code(lambda: ch.notice({})) is None, "a renewal revokes nothing new"


def test_the_text_of_a_refusal_holds_no_input(tmp_path: Path) -> None:
    """A refusal can end in a log, so it must not repeat private text."""
    ch = Channel(tmp_path)
    [r] = admit_all(ch.intake, [{"path": "a.md", "data": "Private wording."}])
    r["data"]["passage_digest"] = sha256("other")
    with pytest.raises(DsiError) as e:
        ch.release([r])
    assert "Private" not in str(e.value) and r["record_id"] not in str(e.value)
