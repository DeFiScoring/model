"""The preflight and the command, over the real intake and a signed synthetic release."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from datasets.dataset_support import ALL, facts, grant, row
from knowledge.knowledge_support import AT, NONE, T0, Channel, code, digest, grant_for, import_members, iso

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.datasets import command
from dsi_intelligence.datasets.materials import from_view
from dsi_intelligence.datasets.preflight import preflight
from dsi_intelligence.intake.importer import list_candidates
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.record import record_id

TEXTS = [{"path": "a.md", "data": "Bridges can halt."}, {"path": "b.md", "data": "Prices can be stale."}]
OPEN = {"version": "none", "ids": [], "digests": [], "families": []}
KNOWN = {"known_at": "2026-01-10T00:00:00Z", "fetched_at": "2026-01-10T00:00:00Z"}


def run(home: Path, *argv: str) -> tuple[int, dict[str, Any]]:
    out: list[str] = []
    status = command.run(list(argv), SimpleNamespace(out=out.append, env={"DSI_HOME": str(home)}), clock=lambda: T0)
    return status, json.loads("".join(out))


def write(file: Path, value: Any) -> str:
    file.write_text(json.dumps(value))
    return str(file)


def _facts_of(c: Any, **over: Any) -> Any:
    return facts({"id": record_id(c), "digest": c["passage_digest"]}, **{**KNOWN, **over})


def test_a_preflight_names_what_every_passage_still_needs(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    import_members(ch.intake, [*TEXTS, *({"path": f"{n}.md", "data": f"Text number {n}."} for n in "cdefg")])
    cs = list_candidates(ch.intake)
    of = [c["citation"]["source_id"] for c in cs]
    grants = [grant_for(s) for s in of[:5]] + [{**grant_for(of[5]), "licence": "unknown"}]
    grants += [grant_for(of[4])]
    given = [_facts_of(cs[0]), _facts_of(cs[1], known_at=None, unknown=dict.fromkeys(("event_at", "published_at", "known_at"), "not stated"))]
    given += [_facts_of(cs[2], passage_digest="0" * 64), _facts_of(cs[4]), _facts_of(cs[5]), _facts_of(cs[6])]
    r = preflight(
        candidates=cs, grants=grants, facts=given, exclusion=exclusion_list(version="v1", digests=[cs[6]["passage_digest"]]), grant_purpose="engineering",
        audience="programme", at=AT,
    )
    assert [x["missing"] for x in r["lines"]] == [
        [], ["known_time_unknown"], ["facts_other_text"], ["facts_missing"], ["several_grants"], ["licence_missing"], ["evaluation_material"],
    ]
    first = r["lines"][0]
    assert first["ready"] == ["retrieval", "embedding"] and first["refused"] == {
        "evaluation": "purpose_not_granted", "research": "purpose_not_granted", "training": "purpose_not_granted",
    }
    assert r["status"] == {"ready": 1, "waiting": 5, "quarantined": 1} and r["coverage"]["protocol"]["retrieval"] == 1
    assert "protocol" not in r["empty_roles"] and "oracle" in r["empty_roles"]


def test_a_withheld_source_is_never_ready(tmp_path: Path) -> None:
    ch = Channel(tmp_path)
    import_members(ch.intake, TEXTS[:1])
    c = {**list_candidates(ch.intake)[0], "access_class": "withheld"}
    r = preflight(
        candidates=[c], grants=[grant_for(c["citation"]["source_id"])], facts=[_facts_of(c)], exclusion=NONE, grant_purpose="engineering",
        audience="programme", at=AT,
    )
    assert r["lines"][0]["missing"] == ["access_class_withheld"] and r["status"] == {"waiting": 1}


def test_the_preflight_command_quarantines_everything_without_the_exclusion_list(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ch = Channel(home)
    import_members(ch.intake, TEXTS)
    cs = list_candidates(ch.intake)
    given = {
        "grants": [grant_for(c["citation"]["source_id"]) for c in cs], "facts": [_facts_of(c) for c in cs], "grant_purpose": "engineering", "audience": "programme",
    }
    status, out = run(home, "preflight", write(tmp_path / "in.json", given), "--at", AT)
    assert status == 1 and out["status"] == {"quarantined": 2} and "missing" in out["exclusion"]
    status, out = run(home, "preflight", write(tmp_path / "in.json", {**given, "exclusion": OPEN}), "--at", AT)
    assert status == 0 and out["status"] == {"ready": 2} and "lines" not in out
    assert run(tmp_path / "empty", "preflight", write(tmp_path / "in.json", {**given, "exclusion": OPEN}), "--at", AT)[0] == 1, "nothing imported is not ready"

def test_redacted_preflight_aggregates_each_purpose_and_current_withdrawals(tmp_path):
    home = tmp_path / "home"
    ch = Channel(home)
    same = "A repeated synthetic market paragraph."
    store, _ = ch.ready([
        {"path": "one.md", "data": same}, {"path": "two.md", "data": same},
        {"path": "old.md", "data": "A passage with expired use rights."},
        {"path": "withdrawn.md", "data": "A passage withdrawn from the release."},
    ])
    view = store.view(use="rag", purpose="engineering", audience="programme")
    gone = next(p for p in view["passages"] if p["text"].startswith("A passage withdrawn"))
    old = next(p for p in view["passages"] if p["text"].startswith("A passage with expired"))
    cs = list_candidates(ch.intake)
    store.apply_notice(ch.notice({"records": [{"record_id": gone["id"], "reason_code": "rights-withdrawn"}]}))
    grants = [p["grant"] if p != old else {**p["grant"], "expires_at": AT} for p in view["passages"]]
    inputs = {
        "facts": [_facts_of(c) for c in cs], "grants": grants, "exclusion": OPEN, "grant_purpose": "engineering", "audience": "programme",
        "knowledge": _input(ch, view["passages"])["knowledge"],
    }
    file = write(tmp_path / "preflight.json", inputs)
    status, out = run(home, "preflight", file, "--at", AT)
    assert status == 1
    assert out["withdrawal_check"]["state"] == "verified" and out["withdrawal_check"]["notice"]["sequence"] == 2
    assert out["by_purpose"]["retrieval"] == {
        "discovered": 4, "eligible": 2, "duplicates": 1, "denied": 0, "expired": 1, "withdrawn": 1, "quarantined": 0,
    }
    assert out["by_purpose"]["training"]["eligible"] == 0
    assert all(c["citation"]["source_id"] not in json.dumps(out) for c in cs) and "lines" not in out


def test_future_facts_and_future_grants_do_not_count_as_eligible_or_expired(tmp_path):
    ch = Channel(tmp_path / "home")
    import_members(ch.intake, TEXTS)
    a, b = list_candidates(ch.intake)
    grants = [grant_for(a["citation"]["source_id"]), grant_for(b["citation"]["source_id"], issued_at="2026-03-01T00:00:00Z")]
    found = preflight(
        candidates=[a, b], grants=grants, facts=[_facts_of(a, known_at="2026-03-01T00:00:00Z", fetched_at="2026-03-02T00:00:00Z"), _facts_of(b)],
        exclusion=NONE, grant_purpose="engineering", audience="programme", at=AT,
    )
    assert found["lines"][0]["missing"] == ["not_yet_known"]
    assert found["by_purpose"]["retrieval"]["denied"] == 2
    assert found["by_purpose"]["retrieval"]["eligible"] == found["by_purpose"]["retrieval"]["expired"] == 0


def _released(home: Path) -> tuple[Channel, Any]:
    ch = Channel(home)
    store, _ = ch.ready([{**t, "grant": {"rights": ALL}} for t in TEXTS])
    return ch, store


def _input(ch: Channel, passages: list[Any], **over: Any) -> dict[str, Any]:
    return {
        "name": "sample", "version": 1, "purpose": "retrieval", "grant_purpose": "engineering", "audience": "programme", "as_of": AT,
        "facts": [facts(p, **KNOWN) for p in passages], "exclusion": OPEN,
        "knowledge": {"dir": str(ch.base / "release"), "watermark": str(ch.base / "mark" / "release.json"), "keyring": ch.keyring, "channel": "synthetic"}, **over,
    }


def test_a_build_reads_the_signed_release_and_never_writes_a_version_twice(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ch, store = _released(home)
    ps = store.view(use="rag", purpose="engineering", audience="programme")["passages"]
    file = write(tmp_path / "in.json", _input(ch, ps))
    status, out = run(home, "build", file)
    assert status == 0 and out["counts"]["items"] == 2 and out["status"] == "not_approved" and "Bridges" not in json.dumps(out)
    kept = home / "research" / "datasets" / "sample-v1.manifest.json"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600 and json.loads(kept.read_text())["release"]["generation"] == 1
    assert run(home, "check", str(kept))[1]["datasets"][0]["manifest_digest"] == out["manifest_digest"]
    assert run(home, "check", str(kept), str(kept))[0] == 1
    before = kept.read_bytes()
    assert code(lambda: run(home, "build", file)) == "dataset_version_exists" and kept.read_bytes() == before


def test_a_withdrawal_in_the_release_reaches_the_next_build_and_the_impact(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ch, store = _released(home)
    a, b = store.view(use="rag", purpose="engineering", audience="programme")["passages"]
    given = _input(ch, [a, b])
    given["facts"][0]["correction_of"] = b["id"]
    later = {"knowledge": given["knowledge"], "facts": given["facts"]}
    out = run(home, "build", write(tmp_path / "in.json", given))[1]
    assert out["reasons"] == {"corrected": 1}
    first = json.loads((home / "research" / "datasets" / "sample-v1.manifest.json").read_text())
    store.apply_notice(ch.notice({"records": [{"record_id": a["id"], "reason_code": "poisoned"}]}))
    status, out = run(home, "build", write(tmp_path / "in.json", {**given, **later, "version": 2, "previous": first}))
    assert status == 1 and out["counts"]["items"] == 0 and out["reasons"] == {"corrected": 1}, "the wrong text must not come back"
    made = {"schema": "dsi.derived-artifact.v1", "id": "index.one", "kind": "embedding-index", "datasets": [first["digest"]], "parents": []}
    status, out = run(home, "impact", write(tmp_path / "impact.json", {"manifests": [first], "derived": [made], "withdrawn": store.revoked()}))
    assert status == 1 and out["datasets"][0]["items"] == 1 and out["artifacts"][0]["action"] == "purge" and a["id"] not in json.dumps(out)


def test_a_release_view_becomes_materials_only_with_facts_for_exactly_this_text(tmp_path: Path) -> None:
    _, store = _released(tmp_path / "home")
    view = store.view(use="rag", purpose="engineering", audience="programme")
    a, b = view["passages"]
    given = {m["id"]: m["facts"] for m in from_view(view, [facts(a, passage_digest="0" * 64)])}
    assert given == {a["id"]: "other_text", b["id"]: "missing"}
    assert code(lambda: from_view(view, [facts(a), facts(a)])) == "duplicate_id"
    assert digest(NONE.digest) and iso(T0) == AT


def test_rows_go_through_the_command_too(tmp_path: Path) -> None:
    given = {
        "name": "prices", "purpose": "research", "audience": "programme", "as_of": AT, "exclusion": OPEN, "role": "oracle", "grants": [grant("feed")],
        "observations": [row("1.5", "2026-01-06T00:00:00Z", fetched_at="2026-01-07T00:00:00Z")],
    }
    status, out = run(tmp_path / "home", "build", write(tmp_path / "in.json", given))
    assert status == 0 and out["counts"]["roles"] == {"oracle": 1}


@pytest.mark.parametrize("argv", [
    [], ["build"], ["preflight", "x"], ["check"], ["check", "a", "b", "c"], ["build", "none.json"], ["impact", "none.json"], ["build", "x", "--at", AT], ["other"],
])
def test_a_wrong_call_is_refused(tmp_path: Path, argv: list[str]) -> None:
    with pytest.raises(DsiError) as e:
        run(tmp_path, *argv)
    assert e.value.kind == "usage"


@pytest.mark.parametrize("given", [
    [], {"purpose": "x"}, {"purpose": "retrieval"}, {"facts": {}}, {"unknown_field": 1}, {"manifests": []},
    {"name": "a", "purpose": "retrieval", "audience": "programme", "as_of": AT, "knowledge": {"dir": "x"}},
])
def test_a_wrong_input_file_is_refused(tmp_path: Path, given: Any) -> None:
    assert code(lambda: run(tmp_path, "build", write(tmp_path / "in.json", given))) == "invalid_arguments"


def test_withdrawal_during_near_scan_leaves_no_manifest(tmp_path, monkeypatch):
    from dsi_intelligence.datasets import build as builder

    home = tmp_path / "home"
    ch, store = _released(home)
    ps = store.view(use="rag", purpose="engineering", audience="programme")["passages"]
    file = write(tmp_path / "in.json", _input(ch, ps))
    scan = builder.near_duplicates

    def withdrawn(*args, **kwargs):
        out = scan(*args, **kwargs)
        store.apply_notice(ch.notice({"records": [{"record_id": ps[0]["id"], "reason_code": "poisoned"}]}))
        return out

    monkeypatch.setattr(builder, "near_duplicates", withdrawn)
    assert code(lambda: run(home, "build", file)) == "dataset_source_changed"
    assert not (home / "research" / "datasets").exists()


def test_cancelled_near_scan_leaves_no_dataset_files(tmp_path, monkeypatch):
    from dsi_intelligence.datasets import build as builder

    home = tmp_path / "home"
    ch, store = _released(home)
    passages = store.view(use="rag", purpose="engineering", audience="programme")["passages"]
    file = write(tmp_path / "in.json", _input(ch, passages))
    scan = builder.near_duplicates
    checks = iter((False, True))
    monkeypatch.setattr(builder, "near_duplicates", lambda *a, **kw: scan(*a, **kw, cancelled=lambda: next(checks)))
    assert code(lambda: run(home, "build", file)) == "near_scan_incomplete"
    assert not (home / "research" / "datasets").exists()


def test_corrupt_release_object_during_near_scan_leaves_no_manifest(tmp_path, monkeypatch):
    from dsi_intelligence.datasets import build as builder

    home = tmp_path / "home"
    ch, store = _released(home)
    ps = store.view(use="rag", purpose="engineering", audience="programme")["passages"]
    file = write(tmp_path / "in.json", _input(ch, ps))
    scan = builder.near_duplicates

    def corrupt(*args, **kwargs):
        out = scan(*args, **kwargs)
        obj = next((ch.base / "release" / "generations").glob("*/objects/*"))
        obj.write_bytes(b"corrupt")
        return out

    monkeypatch.setattr(builder, "near_duplicates", corrupt)
    assert code(lambda: run(home, "build", file)) == "object_digest_mismatch"
    assert not (home / "research" / "datasets").exists()
