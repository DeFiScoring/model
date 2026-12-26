"""Corpus manifests, contamination reports, exclusion and the gate before a release. Translated from the legacy tests.

The scanner belongs to the evaluation and is never imported here. scan() below is a small stand-in that writes the same
format. test_knowledge_parity.py runs the real one.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from knowledge.knowledge_support import (
    AT,
    HOUR,
    NONE,
    USE,
    Channel,
    StandInLedger,
    code,
    context,
    framing_for,
    grant_for,
    import_members,
    iso,
    ports,
    request_for,
)

from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.intake.importer import list_candidates
from dsi_intelligence.knowledge.release.corpus import corpus_manifest, corpus_report, exclusion_from, scan_input
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.gate import build_proven_release, unproven_admissions
from dsi_intelligence.knowledge.release.record import admission_subject, admit, subject_of_record
from dsi_intelligence.knowledge.release.wire import assemble_release, build_notice, build_release
from dsi_intelligence.retrieval.retriever import create_retriever

SECRET = "SYNTHETIC-CANARY-1234"
MEMBERS = [
    {"path": "a.md", "data": "Bridges can halt when validators stop signing.", "family": "f1"},
    {"path": "b.md", "data": f"Leaked. {SECRET}.", "family": "f2"},
    {"path": "c.md", "data": "Another passage of the leaked task family.", "family": "f2"},
]
PARAMETERS = {"near_duplicate": 0.6, "containment": 0.8, "protected_split": "heldout"}


def _chunk() -> dict[str, Any]:
    text = "export const a = 1;"
    h = sha256(text)
    return {
        "id": "code.a", "title": "a.mjs", "text": text, "digest": h,
        "citation": {
            "schema": "dsi.citation.v1", "kind": "git", "repo": "example/synthetic", "commit": "c" * 40, "path": "src/a.mjs", "blob": h[:40],
            "start_line": 1, "end_line": 1, "start_byte": 0, "end_byte": len(text), "span_sha256": h,
        },
    }


CODE = [_chunk()]


def seal(body: dict[str, Any]) -> dict[str, Any]:
    return {**body, "digest": digest(body)}


def scan(corpora: list[dict[str, str]], *, cases: tuple[str, ...] = ("case.one",), answers: tuple[str, ...] = ("case.one",), broken: bool = False) -> dict[str, Any]:
    findings = [{"code": "canary_in_corpus", "a": "case.one", "b": c["id"], "detail": None} for c in corpora if SECRET in c["text"]]
    findings += [{"code": "input_invalid", "a": "x", "b": None, "detail": "answer"}] if broken else []
    return seal({
        "schema": "dsi.contamination-scan/4", "clean": not findings, "findings": findings, "scanned_by": None, "parameters": PARAMETERS,
        "checked": {
            "protected_ids": sorted(cases), "answer_ids": sorted(answers), "corpora": sorted([c["id"], digest(c["text"])] for c in corpora),
            "answers_not_searchable_as_text": 0, "without_canary": ["case.one"],
        },
    })


def report_of(s: Any, m: Any, **o: Any) -> dict[str, Any]:
    return corpus_report(s, m, **{"parameters": PARAMETERS, "case_ids": ["case.one"], **o})


def view_of(tmp_path: Path) -> tuple[Channel, Any, dict[str, Any]]:
    ch = Channel(tmp_path)
    store, _ = ch.ready(MEMBERS)
    return ch, store, store.view(**USE)


def test_a_manifest_lists_every_entry_with_its_permitted_uses_and_holds_no_text(tmp_path: Path) -> None:
    _, _, view = view_of(tmp_path)
    m = corpus_manifest(view=view, chunks=CODE)
    assert m["counts"]["pools"] == {"code": 1, "documents": 3}
    assert next(e for e in m["entries"] if e["pool"] == "documents")["permitted_uses"] == ["storage", "indexing", "rag", "embedding"]
    assert not any(x in json.dumps(m) for x in ("Bridges", "Leaked", "reserve"))
    assert corpus_manifest(view=view, chunks=CODE)["digest"] == m["digest"]
    twice = {**view, "passages": [*view["passages"], view["passages"][0]]}
    assert code(lambda: corpus_manifest(view=twice)) == "duplicate_passage_id"
    other = {**CODE[0], "id": "code.b", "citation": {**CODE[0]["citation"], "commit": "d" * 40}}
    assert code(lambda: corpus_manifest(chunks=[*CODE, other])) == "wrong_revision"


def test_a_leaked_answer_leaves_retrieval_with_its_whole_family_and_the_report_names_no_case(tmp_path: Path) -> None:
    ch, store, view = view_of(tmp_path)
    m = corpus_manifest(view=view, chunks=CODE)
    report = report_of(scan(scan_input(view=view, chunks=CODE)), m)
    assert len(report["contaminated"]) == 1
    assert not any(x in json.dumps(report) for x in ("case.one", "CANARY-1234", "reserve"))
    out = exclusion_from(report, m, version="after-scan", previous={"version": "before", "ids": ["old"], "digests": [], "families": []})
    assert out["list"]["families"] == ["f2"] and "old" in out["list"]["ids"]
    after = ch.open(exclusion=out["port"]).view(**USE)
    assert len(after["passages"]) == 1 and after["hidden"] == []

    def ask(exclusion: Any) -> dict[str, Any]:
        r = create_retriever(documents={"store": store, **USE}, exclusion=exclusion)
        return asyncio.run(r.search(query="leaked task family passage", as_of=iso(ch.time)))

    assert ask(NONE)["status"] == "ok"
    r = ask(out["port"])
    assert r["status"] == "refused" and "CANARY-1234" not in json.dumps(r)


def test_a_scan_that_is_incomplete_for_another_corpus_or_altered_supports_nothing(tmp_path: Path) -> None:
    _, _, view = view_of(tmp_path)
    m, every = corpus_manifest(view=view), scan_input(view=view)
    s = scan(every)
    report = report_of(s, m)
    for bad in (scan(every[1:]), scan(every, answers=()), scan(every, broken=True)):
        assert code(lambda bad=bad: report_of(bad, m)) == "scan_incomplete"
    assert code(lambda: report_of(s, {**m, "entries": m["entries"][1:]})) == "corpus_manifest_changed"
    assert code(lambda: exclusion_from({**report, "contaminated": []}, m, version="x")) == "corpus_report_changed"
    other = corpus_manifest(view=view, chunks=CODE)
    assert code(lambda: exclusion_from(report, other, version="x")) == "corpus_report_for_other_corpus"


def test_a_scan_without_one_protected_answer_with_other_settings_or_without_its_seal_clears_nothing(tmp_path: Path) -> None:
    _, _, view = view_of(tmp_path)
    m = corpus_manifest(view=view)
    s = scan(scan_input(view=view), cases=("case.one", "case.two"))
    assert code(lambda: report_of(s, m, case_ids=["case.one", "case.two"])) == "scan_incomplete"
    assert code(lambda: report_of(s, m, case_ids=[])) == "scan_incomplete"
    assert code(lambda: report_of({**s, "findings": []}, m)) == "scan_malformed"
    assert code(lambda: report_of(s, m, parameters={**PARAMETERS, "containment": 0.99})) == "scan_malformed"
    report = report_of(s, m)
    first = exclusion_from(report, m, version="a")
    assert code(lambda: exclusion_from(report, m, version="b", previous=first)) == "exclusion_malformed"
    assert exclusion_from(report, m, version="b", previous=first["list"])["list"]["ids"] == first["list"]["ids"]


class PlainAdmission:
    """admit() behind the ledger, without a log."""

    subject_of = staticmethod(lambda x: admission_subject(candidate=x["candidate"], grant=x["grant"], framing=x["framing"]))
    authors_of = staticmethod(lambda _x: ["owner-2"])
    admit = staticmethod(lambda x: admit(**x))
    probe = staticmethod(lambda _x: "not_done")


def test_only_records_that_the_authority_admitted_reach_a_release(tmp_path: Path) -> None:
    ledger, ch, ctx = StandInLedger(), Channel(tmp_path), context(authors=["owner-2"])
    import_members(ch.intake, MEMBERS[:2])
    framings = [framing_for(claim="claim.halt", stance="supports"), framing_for(depends_on=["doc.z", "doc.b"])]
    inputs = [
        {"candidate": c, "grant": grant_for(c["citation"]["source_id"]), "framing": f, "decision_id": i, "exclusion": NONE, "at": AT, **ports(ch.intake)}
        for i, (c, f) in enumerate(zip(list_candidates(ch.intake), framings, strict=True), 1)
    ]
    records = []
    for x in inputs:
        r = request_for(PlainAdmission, x, ctx)
        records.append(ledger.run(PlainAdmission, x, ledger.approve(r), r)["result"])
    assert digest(subject_of_record(records[1])) == digest(PlainAdmission.subject_of(inputs[1]))
    logged = {r["record_id"]: {"decision_digest": r["data"]["decision_digest"], "decision_id": r["provenance"]["decision_id"]} for r in records}
    port = {"standing": ledger.standing, "admission_of": lambda r: {"context": ctx, **logged.get(r["record_id"], {})}}
    assert unproven_admissions(records, **port) == []
    release = {
        "channel": "synthetic", "generation": 1, "previous": None, "records": [records[0]], "created_at": AT, "expires_at": "2026-02-05T00:00:00Z",
        "release_id": "rel_synthetic-1",
    }
    assert len(build_proven_release(**release, **port)["objects"]) == 1
    forged = {**deepcopy(records[0]), "title": "Changed after the approval"}
    assert code(lambda: build_proven_release(**{**release, "records": [forged]}, **port)) == "admission_not_proven"
    assert [x["reason"] for x in unproven_admissions([forged], **port)] == ["admission_not_recorded"]
    assert unproven_admissions([records[0]], **{**port, "admission_of": lambda _: None})[0]["reason"] == "no_admission_context"
    assert code(lambda: build_proven_release(**release)) == "authority_missing"
    edits = [
        ("data", "family", "x"), ("data", "injection_suspect", not records[0]["data"]["injection_suspect"]), ("data", "original_ids", '["SYN-9"]'),
        ("data", "decision_digest", "0" * 64), ("provenance", "decision_id", 99), ("data", "confidence", "low"),
    ]
    for part, field, value in edits:
        r = deepcopy(records[0])
        r[part][field] = value
        assert len(unproven_admissions([r], **port)) == 1, field
    r = deepcopy(records[0])
    r["evidence"][0]["quote"] = "other"
    assert len(unproven_admissions([r, {**records[0], "record_id": "doc.other"}], **port)) == 2


def test_a_framing_field_that_no_record_holds_is_refused_and_the_order_of_dependencies_changes_nothing() -> None:
    candidate = {"candidate_id": "cnd_x", "citation": {}, "passage_digest": "", "source_state": "", "access_class": "", "lineage": []}

    def of(framing: Any) -> str:
        return digest(admission_subject(candidate=candidate, grant={}, framing=framing))

    assert of(framing_for(depends_on=["doc.b", "doc.a"])) == of(framing_for(depends_on=["doc.a", "doc.b"]))
    assert code(lambda: of(framing_for(approved=True))) == "framing_malformed"
    for f in (None, {}, framing_for(depends_on="doc.a"), {k: v for k, v in framing_for().items() if k != "title"}):
        assert code(lambda f=f: of(f)) == "framing_malformed"


def test_a_decision_that_was_withdrawn_later_or_an_answer_that_is_no_answer_proves_no_admission(tmp_path: Path) -> None:
    _, [r, *_] = Channel(tmp_path).ready(MEMBERS[:2])
    logged = {"context": context(), "decision_digest": r["data"]["decision_digest"], "decision_id": r["provenance"]["decision_id"]}

    def why(answer: Any) -> list[str]:
        return [x["reason"] for x in unproven_admissions([r], admission_of=lambda _: logged, standing=lambda _: answer)]

    assert why(None) == [] and why("reviewer_withdrawn") == ["admission_reviewer_withdrawn"]
    for x in (False, True, {"status": "done"}, 0, ""):
        assert why(x) == [f"admission_{x}" if isinstance(x, str) else "admission_unknown"], x
    assert code(lambda: unproven_admissions([r], admission_of=lambda _: logged)) == "authority_missing"

    def broken(_: Any) -> None:
        raise DsiError("unavailable", "authority_unavailable")

    assert code(lambda: unproven_admissions([r], admission_of=lambda _: logged, standing=broken)) == "authority_unavailable"


def test_a_record_from_an_unsigned_decision_says_so_and_is_released_only_in_the_synthetic_channel(tmp_path: Path) -> None:
    store, records = Channel(tmp_path).ready(MEMBERS[:1])
    assert [p["decision_checked"] for p in store.view(**USE)["passages"]] == [False]
    release = {"generation": 1, "records": records, "created_at": AT, "expires_at": "2026-02-05T00:00:00Z", "release_id": "rel_test-1"}
    for o in ({"channel": "synthetic"}, {"channel": "production", "simulated": True}):
        assert code(lambda o=o: build_release(**release, **o)) == "admission_not_proven"


def test_a_store_of_a_real_channel_refuses_an_unchecked_record_also_from_a_valid_signature(tmp_path: Path) -> None:
    _, records = Channel(tmp_path / "x").ready(MEMBERS[:1])
    y = Channel(tmp_path / "y")
    store = y.open(channel="production")
    window = {"channel": "production", "expires_at": iso(y.time + HOUR)}

    def go(rs: list[Any], generation: int) -> dict[str, Any]:
        r = assemble_release(**window, generation=generation, records=rs, created_at=iso(y.time), release_id=f"rel_real-{generation}")
        return store.activate(envelope=y.seal("manifest", r["manifest"]), objects=r["objects"])

    store.apply_notice(y.seal("notice", build_notice(**window, issued_at=iso(y.time))))
    assert code(lambda: go(records, 1)) == "admission_not_proven"
    assert code(lambda: store.view(**USE)) == "no_release"
    assert go([{**r, "data": {**r["data"], "decision_checked": True}} for r in records], 2)["records"] == 1


def test_both_known_scan_formats_give_the_same_exclusion_and_the_newer_one_counts_cases_without_a_canary(tmp_path: Path) -> None:
    _, _, view = view_of(tmp_path)
    m = corpus_manifest(view=view)
    s = {k: v for k, v in scan(scan_input(view=view)).items() if k != "digest"}

    def of(n: int, without_canary: Any = None) -> dict[str, Any]:
        checked = {k: v for k, v in s["checked"].items() if k != "without_canary"}
        if without_canary is not None:
            checked["without_canary"] = without_canary
        return report_of(seal({**s, "schema": f"dsi.contamination-scan/{n}", "checked": checked}), m)

    three, four = of(3), of(4, ["case.one"])
    assert [x["cases_without_canary"] for x in (three, four, of(4, []))] == [None, 1, 0]
    assert len(three["contaminated"]) == 1 and four["contaminated"] == three["contaminated"] and "case.one" not in json.dumps(four)
    assert code(lambda: of(4)) == "scan_malformed"
    for n in (2, 5):
        assert code(lambda n=n: of(n, [])) == "scan_malformed"


def test_an_id_that_is_no_text_matches_nothing_and_a_list_cannot_be_changed_later() -> None:
    port = exclusion_list(version="1", ids=["a"])
    assert port.is_excluded({"id": ["a"], "candidate_id": "a"}) and not port.is_excluded({"id": ["a"]})
    with pytest.raises(AttributeError):
        port.ids = frozenset()  # type: ignore[misc]
