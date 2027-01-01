"""Dossiers, their state at one time, and the registry. Translated from the legacy tests."""

from __future__ import annotations

import json
import re
import time
from copy import deepcopy
from typing import Any

import pytest
from protocols.protocols_support import KEY, code, day, edit_dossier

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.protocols.asof import as_of, compare_views, dependencies, incidents, shared_upstreams
from dsi_intelligence.protocols.dossier import check_dossier, dossier_digest
from dsi_intelligence.protocols.registry import create_registry
from dsi_intelligence.protocols.synthetic import synthetic_aave_v3_core

AT = {"block": 300, "known_at": day(20)}
FEED_CLAIMS = ["claim.feed-eth-provider", "claim.feed-steth-provider", "claim.shared-feed-risk"]


def view(block: int, n: int, **o: Any) -> dict[str, Any]:
    return as_of(synthetic_aave_v3_core(), block=block, known_at=day(n), **o)


def ids(v: Any) -> list[str]:
    return [c["id"] for c in v["claims"]]


def impl_of(v: Any) -> list[str]:
    return [e["to"] for e in v["edges"] if e["from"] == "pool" and e["predicate"] == "implemented_by"]


def claim(base: Any, **o: Any) -> dict[str, Any]:
    return {**deepcopy(base), **o}


def deploy(d: Any, at: Any = AT, **o: Any) -> dict[str, Any]:
    return create_registry([d]).deployment(KEY, "pool", **at, **o)


def test_every_edge_shows_its_evidence_source_versions_and_dates() -> None:
    v = view(300, 20)
    assert len(v["edges"]) > 15
    for e in v["edges"]:
        assert e["sources"] and e["independent_groups"] and e["evidence_class"] and e["confidence"]
        assert all(s["revision"] and re.fullmatch(r"[0-9a-f]{64}", s["digest"]) for s in e["sources"])
    assert all(c["review_expires_at"] and c["known_at"] and c["effective"] for c in v["claims"])


def test_an_as_of_query_never_shows_or_mentions_a_later_governance_change() -> None:
    before = view(150, 8)
    assert impl_of(before) == ["pool-impl-1"]
    assert not re.search("impl-2|upgrade|src-gov|src-chain-b|impl-1-ended", json.dumps(before))
    announced = view(150, 13)
    assert impl_of(announced) == ["pool-impl-1"]
    assert announced["scheduled"] == [{"claim_id": "claim.upgrade-proposal", "from_block": 200}]
    assert not any(e["to"] == "pool-impl-2" for e in announced["edges"])


def test_one_upgraded_proxy_has_the_right_implementation_on_both_sides_of_the_block() -> None:
    assert impl_of(view(199, 20)) == ["pool-impl-1"] and impl_of(view(200, 20)) == ["pool-impl-2"] and view(200, 20)["conflicts"] == []

    def at(block: int) -> dict[str, Any]:
        return deploy(synthetic_aave_v3_core(), {"block": block, "known_at": day(20)})["implementation"]

    assert at(199)["source_revision"] == "synthetic-3.0" and at(200)["source_revision"] == "synthetic-3.1"
    assert at(199)["effective"] == {"from_block": 100, "to_block": 200}
    diff = compare_views(view(199, 20), view(200, 20))
    assert "claim.impl-2" in diff["added"] and "claim.impl-1-ended" in diff["removed"]
    assert code(lambda: compare_views(view(199, 20), {**view(199, 20), "dossier_id": "other"})) == "different_dossiers"


def test_a_known_successor_does_not_replace_the_current_implementation_before_its_block() -> None:
    def transition(dossier, claims):
        dossier["claims"].remove(claims["impl-1-ended"])
        claims["impl-2"]["replaces"] = claims["impl-1"]["id"]

    dossier = edit_dossier(transition)
    assert impl_of(as_of(dossier, block=199, known_at=day(20))) == ["pool-impl-1"]
    assert impl_of(as_of(dossier, block=200, known_at=day(20))) == ["pool-impl-2"]


def test_two_pools_with_one_name_stay_two_pools() -> None:
    r = create_registry([synthetic_aave_v3_core()])
    assert [x["entity_id"] for x in r.find_by_label("pool", **AT)] == ["pool", "pool-etherfi"]
    assert r.deployment(KEY, "pool", **AT)["implementation"]["id"] == "pool-impl-2"
    assert r.deployment(KEY, "pool-etherfi", **AT)["implementation"]["id"] == "pool-impl-1"


def test_a_mirrored_source_adds_no_independence_and_dependent_price_feeds_are_shown() -> None:
    v = view(300, 20)
    of = {c["id"]: c for c in v["claims"]}
    assert len(of["claim.threshold"]["sources"]) == 2 and of["claim.threshold"]["independent_groups"] == ["protocol-docs"]
    assert shared_upstreams(v, "oracle") == [{"upstream": "feed-provider", "feeds": ["feed-eth", "feed-steth"]}]
    assert of["claim.shared-feed-risk"]["independent_groups"] == ["feed-docs"]


def test_a_wrapped_asset_brings_its_bridge_into_the_dependencies_with_the_path() -> None:
    deps = {x["entity"]: x for x in dependencies(view(300, 20), "pool")}
    assert deps["bridge"]["path"] == ["claim.collateral-bridged", "claim.bridged-via"] and {"steth", "feed-provider"} <= set(deps)
    assert not {"incident", "atoken"} & set(deps) and not any(x["kind"] == "incident" for x in deps.values())


def test_claims_that_only_rest_on_each_other_are_dropped_as_circular() -> None:
    def circle(o: Any, c: Any) -> None:
        for a, b in (("a", "b"), ("b", "a")):
            o["claims"].append(claim(
                c["threshold"], id=f"claim.{a}", object={"name": f"p-{a}", "value": 1}, evidence_class="expert_judgment", source_ids=[],
                derived_from=[f"claim.{b}"],
            ))

    v = as_of(edit_dossier(circle), **AT)
    assert [e["claim_id"] for e in v["excluded"] if e["reason"] == "circular"] == ["claim.a", "claim.b"] and "claim.a" not in ids(v)


def test_contradictory_findings_are_both_kept_and_marked_and_no_implementation_is_chosen() -> None:
    x = edit_dossier(lambda o, c: o["claims"].append(claim(
        c["impl-2"], id="claim.impl-2-other", object={"entity": "pool-impl-1"}, source_ids=["src-docs"])))
    v = as_of(x, **AT)
    assert v["conflicts"] == [{"slot": "pool implemented_by", "claim_ids": ["claim.impl-2", "claim.impl-2-other"]}]
    assert len([e for e in v["edges"] if e.get("disputed")]) == 2 and deploy(x)["code"] == "conflicting_implementation"


def test_unsupported_deployments_and_missing_facts_abstain() -> None:
    r = create_registry([synthetic_aave_v3_core()])
    for k in ({"network": "eip155:8453"}, {"market": "prime"}, {"protocol_id": "aave-v2"}):
        assert r.view({**KEY, **k}, **AT) == {"status": "abstained", "code": "unsupported_deployment"}
    unsupported = edit_dossier(lambda o, _c: o["support"].update(status="unsupported"))
    assert create_registry([unsupported]).view(KEY, **AT)["code"] == "unsupported_deployment"
    assert r.view(KEY, block=50, known_at=day(20))["code"] == "no_evidence_at_this_time"
    assert r.deployment(KEY, "nothing", **AT)["code"] == "unknown_entity"
    x = r.deployment(KEY, "pool", **AT)
    assert x["address"] == {"unknown": "synthetic dossier"}
    assert x["implementation"]["compiler_settings_digest"] == {"unknown": "no settings claim"}
    assert {d["kind"] for d in x["dependencies"]} == {"oracle", "governance", "access_control", "library"}
    assert code(lambda: create_registry([synthetic_aave_v3_core()] * 2)) == "duplicate_dossier"


def test_a_past_incident_does_not_claim_a_current_exposure() -> None:
    v = view(300, 20)
    assert incidents(v) == [{"incident": "incident-1", "subject": "oracle", "claim_id": "claim.incident", "current_exposure": "unknown"}]
    assert all(x["entity"] != "incident-1" for x in dependencies(v, "pool"))


def test_a_withdrawn_source_removes_its_claims_and_what_was_derived_from_them_and_nothing_else() -> None:
    left, every = ids(view(300, 20, withdrawn=["doc.src-feed"])), ids(view(300, 20))
    assert [x for x in every if x not in left] == FEED_CLAIMS
    assert "claim.threshold" in ids(view(300, 20, withdrawn=["src-mirror"]))
    r = create_registry([synthetic_aave_v3_core()])
    events = r.invalidate(record_ids=["doc.src-feed"], cause="source_revoked", effective_at=day(20), known_at=day(21))
    assert [e["claim_id"] for e in events] == FEED_CLAIMS and events[0]["affected_dossier_ids"] == ["dossier.synthetic-aave-v3-core"]
    impact = create_impact_map()
    r.register(impact)
    assert impact.withdraw(["doc.src-feed"])["invalidate"] == ["dossier:dossier.synthetic-aave-v3-core"]


def test_claims_past_their_review_date_are_left_out() -> None:
    v = as_of(synthetic_aave_v3_core(), block=300, known_at="2026-08-01T00:00:00Z")
    assert v["claims"] == [] and any(e["reason"] == "review_expired" for e in v["excluded"])


def test_lending_borrowing_receipts_and_derivatives_are_separate_typed_claims() -> None:
    assert {"lending", "borrowing", "liquid_staking"} <= {c["domain"] for c in view(300, 20)["claims"]}
    assert code(lambda: check_dossier(edit_dossier(lambda _o, c: c["borrow-weth"].update(domain="loans")))) == "dossier_malformed"


def test_addresses_need_a_source_and_an_unknown_one_needs_a_reason() -> None:
    real = f"0x{'1' * 40}"

    def put(address: Any, synthetic: bool = True) -> Any:
        def change(o: Any, _c: Any) -> None:
            o["synthetic"] = synthetic
            o["entities"][0]["address"] = address

        return check_dossier(edit_dossier(change))

    put({"unknown": "not looked up"})
    for a in (None, {}, {"unknown": ""}, real, {"value": real}, {"value": real, "source_id": "none"}):
        assert code(lambda a=a: put(a)) == "dossier_malformed", a
    with pytest.raises(DsiError, match="synthetic dossier has no real address"):
        put({"value": real, "source_id": "src-docs"})
    with pytest.raises(DsiError, match="without a citation"):
        check_dossier(edit_dossier(lambda o, _c: o.update(synthetic=False)))


def test_provenance_errors_are_refused() -> None:
    cases: list[tuple[Any, str]] = [
        (lambda _o, c: c["priced"].update(source_ids=[]), "observation needs a source"),
        (lambda _o, c: c["impl-2"].update(known_at=day(14)), "known before its source"),
        (lambda _o, c: c["shared-feed-risk"].update(derived_from=["claim.impl-2"]), "missing or later"),
        (lambda _o, c: c["impl-2"]["effective"].update(to_block=200), "effective range"),
        (lambda o, _c: o.update(approved=True), "fields"), (lambda o, _c: o["support"].update(status="approved"), "support"),
    ]
    for change, reason in cases:
        with pytest.raises(DsiError, match=reason):
            check_dossier(edit_dossier(change))


def test_a_withdrawal_claim_removes_the_claim_it_replaces_from_the_day_it_was_known() -> None:
    x = edit_dossier(lambda o, c: o["claims"].append(claim(
        c["emergency"], id="claim.emergency-withdrawn", known_at=day(18), replaces="claim.emergency", withdraws=True)))
    assert [any(e["to"] == "emergency" for e in as_of(x, block=300, known_at=day(n))["edges"]) for n in (17, 18)] == [True, False]


def test_equal_dossiers_have_equal_digests_and_a_view_does_not_change_its_input() -> None:
    x = synthetic_aave_v3_core()
    before = dossier_digest(x)
    as_of(x, **AT)
    assert dossier_digest(x) == before == dossier_digest(synthetic_aave_v3_core())


# Cases from the independent review of the legacy module.


def test_a_hypothesis_is_never_an_implementation_or_an_edge_and_blocks_no_real_evidence() -> None:
    idea = {"id": "claim.guess", "evidence_class": "hypothesis", "source_ids": [], "derived_from": []}

    def alone(o: Any, c: Any) -> None:
        o["claims"] = [x for x in o["claims"] if x["id"] != "claim.impl-2"] + [claim(c["impl-2"], **idea)]

    only = edit_dossier(alone)
    v = as_of(only, **AT)
    assert deploy(only)["code"] == "implementation_without_evidence"
    assert all(e["claim_id"] != "claim.guess" for e in v["edges"]) and [e["claim_id"] for e in v["hypothetical_edges"]] == ["claim.guess"]
    r = deploy(edit_dossier(lambda o, c: o["claims"].append(claim(c["impl-2"], **idea, object={"entity": "pool-impl-1"}))))
    assert r["implementation"]["id"] == "pool-impl-2" and r["hypotheses"] == ["claim.guess"]
    judged = edit_dossier(lambda _o, c: c["impl-2"].update(evidence_class="expert_judgment"))
    assert deploy(judged)["code"] == "implementation_not_observed"


def test_an_address_is_unknown_before_its_source_was_captured_and_after_it_was_withdrawn() -> None:
    real = f"0x{'1' * 40}"
    citation = {
        "schema": "dsi.citation.v1", "kind": "document", "source_id": f"src_{'1' * 32}", "revision": "rev_1", "object_digest": "1" * 64,
        "text_digest": "2" * 64, "locator": {"start_char": 0, "end_char": 9},
    }

    def change(o: Any, _c: Any) -> None:
        o["synthetic"] = False
        for s in o["sources"]:
            s["citation"] = citation
        for e in o["entities"]:
            e["address"] = {"value": real, "source_id": "src-chain-b"} if e["id"] == "pool" else {"unknown": "not looked up"}

    r = create_registry([edit_dossier(change)])

    def address(block: int, n: int, **o: Any) -> Any:
        return r.deployment(KEY, "pool", block=block, known_at=day(n), **o)["address"]

    assert address(300, 20) == real and "unknown" in address(150, 8) and "unknown" in address(150, 20, withdrawn=["src-chain-b"])
    assert "unknown" in r.find_by_label("pool", block=150, known_at=day(8))[0]["address"]


def test_a_conclusion_ends_with_its_premise_at_an_upgrade_and_at_a_review_date() -> None:
    def audited(o: Any, c: Any) -> None:
        o["claims"].append(claim(
            c["impl-2"], id="claim.audited", predicate="parameter", object={"name": "audited", "value": True}, evidence_class="expert_judgment",
            source_ids=[], derived_from=["claim.impl-2"], effective={"from_block": 100, "to_block": None},
        ))
        c["impl-2"]["effective"]["to_block"] = 400

    x = edit_dossier(audited)
    assert "claim.audited" in ids(as_of(x, **AT))
    after = as_of(x, **{**AT, "block": 400})
    assert "claim.audited" not in ids(after)
    assert next(e for e in after["excluded"] if e["claim_id"] == "claim.audited")["reason"] == "premise_lost"
    y = edit_dossier(lambda _o, c: c["feed-eth-provider"].update(review_expires_at=day(19)))
    assert "claim.shared-feed-risk" not in ids(as_of(y, **AT))


def test_a_conclusion_is_as_independent_as_its_weakest_premise_and_long_chains_stay_fast() -> None:
    judged = {"evidence_class": "expert_judgment", "source_ids": [], "known_at": day(16)}
    x = edit_dossier(lambda o, c: o["claims"].append(claim(
        c["threshold"], id="claim.both", object={"name": "both", "value": 1}, derived_from=["claim.threshold", "claim.impl-2"], **judged)))
    assert len(next(c for c in as_of(x, **AT)["claims"] if c["id"] == "claim.both")["independent_groups"]) == 1

    def chain(o: Any, c: Any) -> None:
        above = ["claim.threshold", "claim.impl-2"]
        for i in range(60):
            two = [f"claim.n{i}{s}" for s in "ab"]
            o["claims"] += [claim(c["threshold"], id=n, object={"name": n, "value": 1}, derived_from=above, **judged) for n in two]
            above = two

    big, start = edit_dossier(chain), time.perf_counter()
    assert "claim.n59b" in ids(as_of(big, **AT)) and time.perf_counter() - start < 2


def test_two_governors_or_token_supplies_conflict_equal_findings_do_not_and_another_network_abstains() -> None:
    def change(o: Any, c: Any) -> None:
        o["claims"].append(claim(c["impl-2"], id="claim.impl-2-again"))
        for v in (1, 2):
            o["claims"].append(claim(
                c["threshold"], id=f"claim.supply-{v}", predicate="tokenomics", domain="tokenomics", object={"name": "max_supply", "value": v}))
        o["claims"].append(claim(c["governed"], id="claim.gov-other", object={"entity": "emergency"}))

    x = edit_dossier(change)
    assert sorted(c["slot"] for c in as_of(x, **AT)["conflicts"]) == ["pool governed_by", "wsteth tokenomics max_supply"]
    assert deploy(x)["implementation"]["claim_ids"] == ["claim.impl-2", "claim.impl-2-again"]
    other = edit_dossier(lambda o, _c: o["entities"][0].update(network="eip155:8453"))
    assert other["entities"][0]["id"] == "pool" and deploy(other)["code"] == "entity_on_other_network"


# Cases from the second independent review of the legacy module.


def _without_impl_2(o: Any) -> None:
    o["claims"] = [y for y in o["claims"] if y["id"] != "claim.impl-2" and "claim.impl-2" not in y["derived_from"]]


@pytest.mark.parametrize(("weak", "want"), [("hypothesis", "implementation_without_evidence"), ("expert_judgment", "implementation_not_observed")])
def test_a_calculation_on_a_guess_or_an_opinion_is_no_evidence_for_an_implementation(weak: str, want: str) -> None:
    def change(o: Any, c: Any) -> None:
        _without_impl_2(o)
        calc = {"evidence_class": "deterministic_calculation", "source_ids": [], "derived_from": ["claim.weak"]}
        o["claims"] += [claim(c["impl-2"], id="claim.weak", evidence_class=weak), claim(c["impl-2"], id="claim.calc", **calc)]

    x = edit_dossier(change)
    assert deploy(x)["code"] == want
    assert weak != "hypothesis" or all(e["claim_id"] != "claim.calc" for e in as_of(x, **AT)["edges"])


def test_a_circle_proves_nothing_in_any_order_also_when_one_of_its_claims_has_a_source() -> None:
    calc = ("calc", "deterministic_calculation", ["hyp"], ["src-docs"])
    hyp = ("hyp", "hypothesis", ["calc"], [])
    p, q = ("p", "expert_judgment", ["q"], []), ("q", "expert_judgment", ["p"], [])
    in_circle = re.compile(r"calc|hyp|claim\.[pq]$")
    for specs in ([calc, hyp], [hyp, calc], [("calc", "deterministic_calculation", ["p"], ["src-docs"]), p, q]):
        def change(o: Any, c: Any, specs: Any = specs) -> None:
            _without_impl_2(o)
            for id_, evidence, derived, sources in specs:
                o["claims"].append(claim(
                    c["threshold"], id=f"claim.{id_}", object={"name": id_, "value": 1}, evidence_class=evidence, known_at=day(16),
                    derived_from=[f"claim.{x}" for x in derived], source_ids=sources,
                ))

        v = as_of(edit_dossier(change), **AT)
        assert not any(in_circle.search(x) for x in ids(v))
        assert len([e for e in v["excluded"] if in_circle.search(e["claim_id"])]) == len(specs)


def test_the_lookup_abstains_when_a_dropped_circular_claim_names_an_implementation() -> None:
    def change(o: Any, c: Any) -> None:
        note = {"evidence_class": "expert_judgment", "source_ids": [], "known_at": c["impl-2"]["known_at"], "derived_from": ["claim.impl-2"]}
        o["claims"] += [claim(c["impl-2"], id="claim.other", object={"entity": "pool-impl-1"}), claim(c["threshold"], id="claim.note", **note)]
        c["impl-2"]["derived_from"] = ["claim.note"]

    r = deploy(edit_dossier(change))
    assert r["code"] == "implementation_in_circle" and r["claim_ids"] == ["claim.impl-2"]


def test_two_sources_with_the_same_bytes_are_one_origin_also_after_one_was_withdrawn() -> None:
    d = synthetic_aave_v3_core()
    c = next(x for x in as_of(d, **AT)["claims"] if len(x["source_ids"]) == 1 and not x["derived_from"])
    s = next(x for x in d["sources"] if x["id"] == c["source_ids"][0])

    def add(id: str, digest: str) -> None:
        d["sources"].append({**s, "id": id, "upstream_group": f"mirror-{id}", "digest": digest, "record_id": f"doc.{id}"})
        next(x for x in d["claims"] if x["id"] == c["id"])["source_ids"].append(id)

    def groups(**o: Any) -> int:
        return len(next(x for x in as_of(d, **AT, **o)["claims"] if x["id"] == c["id"])["independent_groups"])

    add("copy-a", s["digest"])
    assert groups() == 1 and groups(withdrawn=[s["id"]]) == 1
    add("copy-b", "e" * 64)
    assert groups() == 2, "other bytes from another group"


def test_a_view_needs_a_block_and_a_time() -> None:
    d = synthetic_aave_v3_core()
    for block, known_at in ((-1, day(20)), (True, day(20)), (1.5, day(20)), (None, day(20)), (300, "2026-01-20"), (300, None)):
        assert code(lambda b=block, k=known_at: as_of(d, block=b, known_at=k)) == "as_of_required"
