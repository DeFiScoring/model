"""Publishing a stored report, refusing to, and what a consumer has to notice."""

from __future__ import annotations

import asyncio
import copy
import io as streams
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from approvals.approval_support import now_ms
from conftest import Repo
from workflows.workflow_support import ANOMALY, MINUTE, NETWORK, NOTE, QUESTION, Case, Json, StandIn, rust

from dsi_intelligence.core.canonical import canonical, digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.core.wire import call
from dsi_intelligence.platform_contract.command import run
from dsi_intelligence.platform_contract.consumer import accept, cache_key, render
from dsi_intelligence.platform_contract.contract import PARTS, REFUSALS, check_result
from dsi_intelligence.platform_contract.describe import describe, mcp_tool
from dsi_intelligence.workflows import bundle

VECTORS = json.loads(Path(__file__).with_name("consumer-vectors.v1.json").read_text())
PROGRAM = Path(sys.executable).with_name("dsi-intelligence")


@pytest.fixture
def case(repo: Repo, tmp_path: Path) -> Case:
    return Case(repo, tmp_path, rust if ANOMALY else StandIn)


def ask(case: Case, id: str, *, message: Json | None = None, knowledge: bool = True, **over: Any) -> Json:
    """Sends one request to the service. {request, output, error, log}"""
    request = {
        "schema": "dsi.platform-request.v1", "kind": "protocol_intelligence", "report": id, "audience": "public", "network": NETWORK,
        "revision": case.revision, "max_age_ms": 15 * MINUTE, **over}
    m = {"schema": "dsi.process-request.v1", "id": "request.one", "command": "platform.report", "revision": None, "input": request,
         "input_digest": digest(request), "deadline_ms": 10_000, **(message or {})}
    out, log = streams.BytesIO(), []
    argv = ["serve", *(["--knowledge", str(case.knowledge)] if knowledge else [])]
    env = {"DSI_HOME": str(case.home), "DSI_WEBSITE_REPO": str(case.repo.dir)}
    code = asyncio.run(run(argv, SimpleNamespace(err=log.append), env=env, clock=lambda: case.ch.time, streams=(streams.BytesIO(canonical(m).encode() + b"\n"), out)))
    assert code == 0
    answer = json.loads(out.getvalue())
    return {"request": request, "output": answer["output"], "error": answer["error"], "raw": out.getvalue(), "log": "".join(log)}


def refused(r: Json, code: str) -> bool:
    return r["output"] is None and r["error"] == {"kind": REFUSALS[code], "code": code}


def test_a_report_becomes_a_public_result_that_a_consumer_accepts(case: Case) -> None:
    id = case.go()["bundle"]
    r = ask(case, id)
    out = accept(r["output"], r["request"], now=case.ch.time)
    assert (out["status"], out["reason"], r["log"]) == ("answered", "claims_need_a_reader", "")
    assert out["withheld"] == [{"what": "model_claims", "count": 2, "reason": "not_read_by_a_person"}]
    assert [(i["subject"], i["category"], i["providers"]) for i in out["incidents"]] == [("market.one", "provider_incident", ["feed.c"])]
    assert {e["kind"] for e in out["evidence"]} == {"computation", "research", "source-code"}
    assert out["expires_at"] == iso(case.ch.time + 15 * MINUTE)
    text = render(out)
    assert "gives no score" in text.splitlines()[0] and "provider_incident" in text and f"Not current after {out['expires_at']}" in text


def test_the_public_never_gets_model_text_a_question_a_quote_or_a_path_of_this_computer(case: Case) -> None:
    r = ask(case, case.go()["bundle"])
    said = r["raw"].decode() + render(r["output"])
    for private in ("runbook asks", QUESTION[:30], NOTE[30:60], "function", str(case.base), str(case.home), "scripted"):
        assert private not in said, private


def test_each_kind_has_its_own_parts(case: Case) -> None:
    id = case.go()["bundle"]
    for kind, parts in PARTS.items():
        out = accept(*(lambda r: (r["output"], r["request"]))(ask(case, id, kind=kind)), now=case.ch.time)
        assert {p for p in ("statements", "incidents") if out[p] is not None} == set(parts)


def test_without_a_model_the_calculation_is_still_published(case: Case) -> None:
    out = ask(case, case.go(None)["bundle"])["output"]
    assert (out["status"], out["reason"], out["method"]["model"], out["withheld"]) == ("abstained", "no_model_available", {"state": "none", "digest": None}, [])
    assert out["statements"]


def test_an_unknown_a_private_a_changed_and_a_failed_report_look_the_same(repo: Repo, tmp_path: Path) -> None:
    case = Case(repo, tmp_path, access="programme-internal")
    # Without a model the report abstains, and it still lists the internal passage.
    private = case.go(None)
    denied = case.go()
    changed = case.go(None, question="Which provider incident does the cohort of the Heron market show?")
    (changed["dir"] / "report.json").chmod(0o600)
    (changed["dir"] / "report.json").write_bytes(changed["files"]["report.json"].replace(b"abstained", b"answered."))
    answers = {name: ask(case, id) for name, id in {
        "bundle_not_found": "0" * 64, "evidence_not_public": private["bundle"], "report_has_no_result": denied["bundle"], "bundle_changed": changed["bundle"]}.items()}
    for why, r in answers.items():
        assert refused(r, "not_available"), why
        assert r["log"] == f"platform: not_available ({why})\n"
    assert len({canonical(r["error"]) for r in answers.values()}) == 1


@pytest.mark.parametrize(("over", "code"), [
    ({"audience": "internal"}, "authority_unavailable"), ({"network": "net.other"}, "wrong_network"), ({"revision": "a" * 40}, "revision_changed"),
    ({"schema": "dsi.platform-request.v2"}, "invalid_platform_request"), ({"score": 1}, "invalid_platform_request"), ({"max_age_ms": 900_001}, "invalid_platform_request"),
    ({"kind": "risk_score"}, "invalid_platform_request"), ({"network": NETWORK + "\n"}, "invalid_platform_request"),
    ({"message": {"command": "platform.publish"}}, "unknown_command"), ({"message": {"revision": "b" * 40}}, "revision_changed"),
])
def test_requests_that_get_no_result(case: Case, over: Json, code: str) -> None:
    assert refused(ask(case, case.go(None)["bundle"], **over), code)


def test_an_internal_reader_is_refused_before_anything_is_opened(case: Case) -> None:
    r = ask(case, "0" * 64, audience="internal")
    assert refused(r, "authority_unavailable") and r["log"] == ""


def test_a_report_ends_with_its_time(case: Case) -> None:
    id = case.go(None)["bundle"]
    case.ch.time += 2 * MINUTE - 1
    assert ask(case, id, max_age_ms=2 * MINUTE)["output"]
    case.ch.time += 1
    assert refused(ask(case, id, max_age_ms=2 * MINUTE), "stale_report")
    case.ch.time -= 60 * MINUTE
    assert refused(ask(case, id), "stale_report")


def test_a_source_that_was_withdrawn_after_the_report_ends_it(case: Case) -> None:
    id = case.go()["bundle"]
    assert ask(case, id)["output"]
    case.ch.time += MINUTE
    case.store.apply_notice(case.ch.notice({"records": [{"record_id": case.records[0]["record_id"], "reason_code": "incorrect"}]}))
    r = ask(case, id)
    assert refused(r, "evidence_withdrawn") and r["log"] == ""


def test_a_source_that_cannot_be_read_is_not_taken_as_good(case: Case) -> None:
    id = case.go()["bundle"]
    r = ask(case, id, knowledge=False)
    assert refused(r, "source_unreadable") and r["log"] == "platform: source_unreadable (release_store_required)\n"
    shutil.rmtree(case.home / "code-index")
    r = ask(case, id)
    assert refused(r, "source_unreadable") and str(case.home) not in r["log"]


def test_a_calculation_that_does_not_fit_its_digest_is_not_published(case: Case) -> None:
    done = case.go(None)
    files = {n: d for n, d in done["files"].items() if n != bundle.MANIFEST}
    files["calculation.ndjson"] = files["calculation.ndjson"].replace(b"feed.c", b"feed.d")
    forged = bundle.save(done["dir"].parent, files)
    r = ask(case, forged)
    assert refused(r, "not_available") and "calculation_receipt_does_not_match" in r["log"]


# --- the consumer ---------------------------------------------------------------------------------------------------------


def changed(value: Any, change: Json) -> Any:
    """change: {path: new value}. A path is `a.0.b`, and null as the only value of `drop` removes a field."""
    out = copy.deepcopy(value)
    for path, new in change.items():
        *way, last = path.split(".")
        at = out
        for step in way:
            at = at[int(step) if isinstance(at, list) else step]
        if new == {"drop": None}:
            del at[last]
        else:
            at[int(last) if isinstance(at, list) else last] = new
    return out


@pytest.mark.parametrize("v", VECTORS["cases"], ids=lambda v: v["name"])
def test_consumer_vectors(v: Json) -> None:
    result, request = changed(VECTORS["result"], v["result"]), changed(VECTORS["request"], v["request"])
    if v["code"] is None:
        assert accept(result, request, now=v["now"]) == result
        return
    with pytest.raises(DsiError) as e:
        accept(result, request, now=v["now"])
    assert e.value.code == v["code"]


def test_every_field_is_needed_and_none_may_be_added() -> None:
    def places(v: Any, at: tuple[Any, ...] = ()) -> Any:
        if isinstance(v, dict):
            yield at
            for k, x in v.items():
                yield from places(x, (*at, k))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                yield from places(x, (*at, i))

    def at(v: Any, way: tuple[Any, ...]) -> Any:
        for step in way:
            v = v[step]
        return v

    n, good = 0, VECTORS["result"]
    for way in places(good):
        for act in (*(lambda o, k=k: o.pop(k) for k in at(good, way)), lambda o: o.update(score="72"), lambda o: o.update(probability="0.1")):
            bad = copy.deepcopy(good)
            act(at(bad, way))
            with pytest.raises(DsiError):
                check_result(bad)
            n += 1
    assert n > 80


def test_a_cache_entry_belongs_to_one_audience_one_request_and_one_publisher() -> None:
    r, p = VECTORS["request"], "a" * 64
    keys = {cache_key(x, publisher=y) for x, y in ((r, p), (r, "b" * 64), ({**r, "audience": "internal"}, p), ({**r, "network": "net.two"}, p), ({**r, "max_age_ms": 1}, p))}
    assert len(keys) == 5 and cache_key(dict(reversed(r.items())), publisher=p) == cache_key(r, publisher=p)


# --- interfaces and installed programs -------------------------------------------------------------------------------------


def test_the_interface_is_made_from_the_contract_and_offers_no_choice_of_audience() -> None:
    d, tool = describe(), mcp_tool()
    assert d["status"] == "proposed_not_deployed" and set(d["refusals"]) == set(REFUSALS)
    assert not {"audience", "schema"} & tool["inputSchema"]["properties"].keys() and tool["inputSchema"]["additionalProperties"] is False
    assert tool["annotations"]["readOnlyHint"] is True and "score" not in json.dumps(tool["outgoing_fields"])
    refs = lambda v: {x["$ref"] for x in walk(v) if "$ref" in x}
    for form in (d["request"], d["result"], tool["inputSchema"]):
        assert refs(form) <= {f"#/$defs/{n}" for n in form["$defs"]}


def walk(v: Any) -> Any:
    if isinstance(v, dict):
        yield v
        v = list(v.values())
    for x in v if isinstance(v, list) else ():
        yield from walk(x)


@pytest.mark.parametrize("make", [StandIn, pytest.param(rust, marks=pytest.mark.skipif(not ANOMALY, reason="set DSI_ANOMALY_BIN to the built dsi-anomaly"))])
def test_the_installed_program_answers_over_the_process_protocol(repo: Repo, tmp_path: Path, make: Callable[[Path], Any]) -> None:
    case = Case(repo, tmp_path, make, now=now_ms() // MINUTE * MINUTE)
    id = case.go()["bundle"]
    request = {**ask(case, id)["request"]}
    env = {"DSI_HOME": str(case.home), "DSI_WEBSITE_REPO": str(case.repo.dir), "PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}
    go = lambda r: call([str(PROGRAM), "platform", "serve", "--knowledge", str(case.knowledge)], env=env, cwd="/", command="platform.report", value=r, deadline_ms=20_000)
    out = accept(go(request), request, now=now_ms())
    assert [i["category"] for i in out["incidents"]] == ["provider_incident"]
    with pytest.raises(DsiError) as e:
        go({**request, "report": "0" * 64})
    assert (e.value.kind, e.value.code) == ("refused", "not_available")
