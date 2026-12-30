"""A synthetic two-date Comet review with independent financial and export assertions."""

import csv
import io
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from dsi_intelligence.commercial.review import Account, Correction, Leg, Surface, View, _question, reconstruct, view_id
from dsi_intelligence.core.canonical import canonical, digest, loads, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.domain_tools.client import Calculation, _calculation

FIRST = "2026-03-01T10:00:00Z"
SECOND = "2026-03-02T10:00:00Z"
LATE = "2026-03-02T11:00:00Z"
CHAIN = "eip155:1"
REV = "f3f0f17357686b03d8c7d05cbed56c7d9168c20d"
CANONICAL = {(CHAIN, 100): "frozen-first", (CHAIN, 101): "frozen-second"}
ALLOWED = frozenset({"report", "csv", "json", "offline", "app"})


def views() -> tuple[View, View]:
    collateral = Leg("SYNTH-ETH", "collateral", "2000000000000000000", 18, "1250", FIRST, FIRST, "1" * 64, True)
    debt = Leg("SYNTH-USD", "debt", "1000000000", 6, "1", FIRST, FIRST, "2" * 64, True)
    first = View(
        CHAIN,
        100,
        CANONICAL[CHAIN, 100],
        True,
        FIRST,
        FIRST,
        "lending.comet.account/1",
        "3" * 64,
        "4" * 64,
        (Account("synthetic-comet", "sample-account", (collateral, debt), 10**15, (7000, 8000, 9000)),),
        REV,
    )
    marked = replace(collateral, price_usd="1000", price_at=SECOND, price_known_at=SECOND, price_evidence="5" * 64)
    borrowed = replace(debt, units="1200000000", price_at=SECOND, price_known_at=SECOND, price_evidence="6" * 64)
    second = replace(
        first,
        height=101,
        block_hash=CANONICAL[CHAIN, 101],
        event_at=SECOND,
        known_at=SECOND,
        evidence="7" * 64,
        accounts=(replace(first.accounts[0], legs=(marked, borrowed)),),
    )
    return first, second


def stub_replay(question):
    """Stand-in for report boundary cases. The native integration test uses separate hand-worked expected results."""
    inputs = question["input"]
    (asset,) = inputs["assets"]
    base = inputs["base"]
    collateral = int(asset["balance"]) * int(asset["price"]) // int(asset["scale"])
    debt = int(inputs["principal"]) * int(base["price"]) // int(base["scale"])
    threshold = collateral * int(asset["liquidate_factor"]) // 10**18
    capacity = max(0, collateral * int(asset["borrow_factor"]) // 10**18 - debt) * int(base["scale"]) // int(base["price"])
    output = {
        "collateral_value": str(collateral),
        "debt_value": str(debt),
        "liquidation_limit": str(threshold),
        "capacity": str(capacity),
        "liquidatable": debt > threshold,
    }
    receipt = {"call_digest": digest(question), "result_digest": digest(output), "basis": "observed", "state": "calculated"}
    return Calculation("calculated", None, output, receipt, digest(receipt))


def typed_observation(view: View, collateral: str, debt: str, *, capacity=None, receipt=None) -> dict:
    """The reader supplies hand-worked amounts. Only receipt identity comes from the source replay."""
    collateral_limit = {"2500": "2000", "2000": "1600"}[collateral]
    if capacity is None:
        capacity = {("2500", "1000"): "750", ("2000", "1200"): "200", ("2000", "1100"): "300"}[collateral, debt]
    if receipt is None:
        receipt = stub_replay(_question(view, view.accounts[0], 3600)).receipt_digest
    return {
        "revision": view_id(view),
        "source_revision": view.source_revision,
        "event_at": view.event_at,
        "known_at": view.known_at,
        "chain": CHAIN,
        "height": view.height,
        "block": view.block_hash,
        "method": "lending.comet.account/1",
        "method_revision": "3" * 64,
        "model_revision": None,
        "evidence": view.evidence,
        "unit": "USD",
        "basis": "observed",
        "market_liquidity": "market_liquidity_unobserved",
        "accounts": [
            {
                "deployment": "synthetic-comet",
                "account": "sample-account",
                "collateral": collateral,
                "debt": debt,
                "receipt": receipt,
                "liquidation_limit": collateral_limit,
                "liquidatable": False,
                "borrow_capacity": capacity,
                "capacity_asset": "SYNTH-USD",
            }
        ],
    }


def run(before, after, *, at=SECOND, surfaces=(), canonical=CANONICAL, correction=None, replay=stub_replay, withdrawn=frozenset()):
    return reconstruct(
        before,
        after,
        known_at=at,
        canonical=canonical,
        max_price_age_seconds=3600,
        surfaces=surfaces,
        allowed=ALLOWED,
        correction=correction,
        replay=replay,
        withdrawn=withdrawn,
    )


def test_dated_exposure_and_price_changes_match_the_permitted_observations():
    first, second = views()
    observed = {"before": typed_observation(first, "2500", "1000"), "after": typed_observation(second, "2000", "1200")}

    # The CSV reader receives independently written display-independent
    # numbers with decimal trailing zeros from the synthetic observation.
    def from_csv(frame, raw):
        return {**frame, "accounts": [{**frame["accounts"][0], **row} for row in csv.DictReader(io.StringIO(raw))]}

    csv_result = {
        "before": from_csv(observed["before"], "deployment,account,collateral,debt\nsynthetic-comet,sample-account,2500.00,1000.000\n"),
        "after": from_csv(observed["after"], "deployment,account,collateral,debt\nsynthetic-comet,sample-account,2000.00,1200.000\n"),
    }
    surfaces = tuple(Surface(n, "observed", None, observed) for n in ("report", "json", "offline", "app"))
    surfaces += (Surface("csv", "observed", None, csv_result),)
    surfaces += (Surface("pdf", "denied", "rendering_not_authorized"),)
    report = run(first, second, surfaces=surfaces)
    assert report == run(first, second, surfaces=surfaces)
    assert report["state"] == "full"
    assert report["original"] == observed
    (change,) = report["changes"]
    assert change["drivers"] == ["exposure", "valuation"]
    assert [(x["side"], x["exposure_usd"], x["valuation_usd"], x["change_usd"]) for x in change["legs"]] == [
        ("collateral", "0", "-500", "-500"),
        ("debt", "200", "0", "200"),
    ]
    assert change["risk"] == {
        "liquidation_limit_change_usd": "-400",
        "liquidatable_before": False,
        "liquidatable_after": False,
        "borrow_capacity_change": "-550",
        "capacity_asset": "SYNTH-USD",
    }
    assert [r["surface"] for r in report["surfaces"] if r["revision_check_required"]] == ["offline"]


def test_a_late_correction_keeps_first_reading_and_supersedes_the_offline_copy():
    first, second = views()
    a = second.accounts[0]
    corrected = replace(second, known_at=LATE, evidence="8" * 64, accounts=(replace(a, legs=(a.legs[0], replace(a.legs[1], units="1100000000"))),))
    original = {"before": typed_observation(first, "2500", "1000"), "after": typed_observation(second, "2000", "1200")}
    revised = {"before": original["before"], "after": typed_observation(corrected, "2000", "1100")}
    correction = Correction(view_id(second), corrected)
    historic = run(first, second, correction=correction)
    assert historic == run(first, second)
    assert historic == run(first, second, correction=Correction("9" * 64, corrected))
    result = run(
        first, second, at=LATE, correction=correction, surfaces=(Surface("report", "observed", None, revised), Surface("offline", "observed", None, original))
    )
    assert result["original"] == historic["original"] == original
    assert result["current"] == revised
    assert result["correction"] == {
        "replaces": view_id(second),
        "replacement": view_id(corrected),
        "known_at": LATE,
        "driver": "correction",
        "adjustments": [{"deployment": "synthetic-comet", "account": "sample-account", "field": "debt", "unit": "USD", "delta": "-100"}],
    }
    assert result["state"] == "partial"
    assert result["changes"][0]["legs"][1]["exposure_usd"] == "100"
    assert {x["surface"]: x["state"] for x in result["surfaces"]}["offline"] == "superseded"
    with pytest.raises(DsiError, match="correction_link_invalid"):
        run(first, second, at=LATE, correction=Correction("9" * 64, corrected))


@pytest.mark.parametrize(
    ("which", "reason"),
    [
        ("stale", "stale_price"),
        ("future", "future_price"),
        ("late_price", "future_price_knowledge"),
        ("reorg", "block_reorganized"),
        ("unknown_block", "canonical_block_missing"),
        ("denied", "input_denied"),
        ("unfinalized", "block_not_final"),
        ("late", "future_observation"),
        ("missing_evidence", "observation_evidence_invalid"),
    ],
)
def test_unusable_observations_cannot_generate_an_exact_delta(which, reason):
    first, second = views()
    account, chain = second.accounts[0], CANONICAL
    if which in ("stale", "future", "late_price", "denied"):
        collateral = account.legs[0]
        if which == "denied":
            collateral = replace(collateral, admitted=False)
        elif which == "late_price":
            collateral = replace(collateral, price_known_at=LATE)
        else:
            collateral = replace(collateral, price_at=FIRST if which == "stale" else LATE)
        second = replace(second, accounts=(replace(account, legs=(collateral, account.legs[1])),))
    elif which in ("reorg", "unknown_block"):
        chain = {(CHAIN, 100): CANONICAL[CHAIN, 100]}
        if which == "reorg":
            chain[CHAIN, 101] = "replacement"
    else:
        second = replace(second, **{"unfinalized": {"finalized": False}, "late": {"known_at": LATE}, "missing_evidence": {"evidence": ""}}[which])
    report = run(first, second, canonical=chain)
    assert (report["state"], report["reason"], report["current"]) == ("unavailable", reason, None)


def test_duplicate_exposure_wrong_units_method_revisions_and_bad_surface_permissions():
    first, second = views()
    with pytest.raises(DsiError, match="duplicate_exposure"):
        run(first, replace(second, accounts=second.accounts * 2))
    with pytest.raises(DsiError, match="token_units_invalid"):
        second_bad = replace(second.accounts[0], legs=(replace(second.accounts[0].legs[0], decimals=37), second.accounts[0].legs[1]))
        run(first, replace(second, accounts=(second_bad,)))
    changed = run(first, replace(second, method_revision="9" * 64))
    assert changed["changes"][0]["drivers"] == ["methodology"]
    changed = run(first, replace(second, model_revision="5" * 64))
    assert changed["changes"][0]["reason"] == "model_revision_changed"
    unchanged = replace(
        first,
        event_at=SECOND,
        known_at=SECOND,
        height=101,
        block_hash=CANONICAL[CHAIN, 101],
        accounts=(replace(first.accounts[0], legs=tuple(replace(l, price_at=SECOND, price_known_at=SECOND) for l in first.accounts[0].legs)),),
    )
    assert run(first, unchanged)["changes"][0]["drivers"] == ["unchanged"]
    wrong = {"before": typed_observation(first, "2500", "1000"), "after": {**typed_observation(second, "2000", "1200"), "unit": "EUR"}}
    bad = run(first, second, surfaces=(Surface("json", "observed", None, wrong), Surface("pdf", "observed", None, wrong)))
    reasons = {x["surface"]: x["reason"] for x in bad["surfaces"]}
    assert reasons["json"] == "projection_differs" and reasons["pdf"] == "surface_not_authorized"
    retimed = {"before": typed_observation(first, "2500", "1000"), "after": {**typed_observation(second, "2000", "1200"), "known_at": LATE}}
    late = run(first, second, surfaces=(Surface("offline", "observed", None, retimed),))
    assert next(x for x in late["surfaces"] if x["surface"] == "offline")["reason"] == "projection_differs"


def test_real_rust_account_outputs_match_two_hand_worked_frames():
    # A missing installed reference stays visible in the test summary.
    binary, wanted = os.getenv("DSI_DOMAIN_PROGRAM"), os.getenv("DSI_DOMAIN_PROGRAM_SHA256")
    if binary is None:
        pytest.skip("set DSI_DOMAIN_PROGRAM to the locked Rust answer_pack binary")
    assert wanted and sha256(Path(binary).read_bytes()) == wanted

    def native_replay(query):
        raw = subprocess.check_output([binary], input=(canonical(query) + "\n").encode(), timeout=20, env={})
        return _calculation(query, loads(raw), {"version": "0.1.0", "digest": "b" * 64})

    first, second = views()
    before = typed_observation(first, "2500", "1000", receipt=native_replay(_question(first, first.accounts[0], 3600)).receipt_digest)
    after = typed_observation(second, "2000", "1200", receipt=native_replay(_question(second, second.accounts[0], 3600)).receipt_digest)
    expected = {"before": before, "after": after}
    surfaces = tuple(Surface(name, "observed", None, expected) for name in sorted(ALLOWED))
    surfaces += (Surface("pdf", "denied", "rendering_not_authorized"),)
    report = run(first, second, surfaces=surfaces, replay=native_replay)
    assert report["state"] == "full"
    assert report["current"] == expected

    account = second.accounts[0]
    corrected = replace(
        second, known_at=LATE, evidence="8" * 64, accounts=(replace(account, legs=(account.legs[0], replace(account.legs[1], units="1100000000"))),)
    )
    revised = run(first, second, at=LATE, replay=native_replay, correction=Correction(view_id(second), corrected), surfaces=surfaces)
    assert revised["current"]["after"]["accounts"][0]["debt"] == "1100"
    assert revised["current"]["after"]["accounts"][0]["borrow_capacity"] == "300"
    assert revised["original"] == expected
    assert revised["surfaces"][-1]["state"] == "superseded"


def test_unsupported_method_and_incomplete_account_refuse_exact_totals():
    first, second = views()
    other_method = run(first, replace(second, method="lending.aave.account/1"))
    assert (other_method["state"], other_method["reason"], other_method["current"]) == (
        "unavailable",
        "unsupported_review_method",
        None,
    )
    incomplete = replace(second.accounts[0], legs=second.accounts[0].legs[:1])
    with pytest.raises(DsiError, match="market_scope_not_supported"):
        run(first, replace(second, accounts=(incomplete,)))


def test_unavailable_product_rendering_is_visible_and_incompatible_accounts_are_separate():
    first, second = views()
    marked = {"before": typed_observation(first, "2500", "1000"), "after": typed_observation(second, "2000", "1200")}
    result = run(
        first,
        second,
        surfaces=(
            Surface("report", "observed", None, marked),
            Surface("offline", "observed", None, marked),
            Surface("app", "unavailable", "product_fixture_not_provided"),
            Surface("pdf", "denied", "rendering_not_authorized"),
        ),
    )
    assert result["state"] == "partial"
    app = next(r for r in result["surfaces"] if r["surface"] == "app")
    assert app["state"] == "unavailable" and app["reason"] == "product_fixture_not_provided"
    other = replace(second, accounts=(replace(second.accounts[0], deployment="different-market"),))
    changes = run(first, other)["changes"]
    assert {r["deployment"] for r in changes} == {"synthetic-comet", "different-market"}
    assert all(r["drivers"] == ["indeterminate"] for r in changes)


def test_unverified_or_substituted_receipts_withhold_all_values():
    first, second = views()
    assert run(first, second, replay=None)["reason"] == "review_calculation_missing"
    source = stub_replay(_question(first, first.accounts[0], 3600))
    assert run(first, second, replay=lambda _: source)["reason"] == "review_receipt_mismatch"
    foreign = replace(second, accounts=(replace(second.accounts[0], account="foreign-account"),))

    def wrong_scope(question):
        if question["as_of"] == FIRST:
            return stub_replay(question)
        return stub_replay(_question(foreign, foreign.accounts[0], 3600))

    assert run(first, second, replay=wrong_scope)["reason"] == "review_receipt_mismatch"

    def receipt_with_wrong_basis(question):
        answer = stub_replay(question)
        receipt = {**answer.receipt, "basis": "scenario"}
        return replace(answer, receipt=receipt, receipt_digest=digest(receipt))

    def receipt_with_wrong_amount(question):
        answer = stub_replay(question)
        result = {**answer.result, "debt_value": "1"}
        receipt = {**answer.receipt, "result_digest": digest(result)}
        return replace(answer, result=result, receipt=receipt, receipt_digest=digest(receipt))

    for replay, reason in ((receipt_with_wrong_basis, "review_receipt_mismatch"), (receipt_with_wrong_amount, "review_independent_amount_mismatch")):
        result = run(first, second, replay=replay)
        assert (result["state"], result["reason"], result["current"]) == ("unavailable", reason, None)
    assert run(first, second, withdrawn=frozenset({view_id(second)}))["reason"] == "observation_withdrawn"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("liquidatable", True),
        ("borrow_capacity", "201"),
        ("liquidation_limit", "1599"),
        ("capacity_asset", "SYNTH-ETH"),
        ("receipt", "0" * 64),
    ],
)
def test_surface_must_keep_risk_fields_units_and_receipt(field, value):
    first, second = views()
    before, after = typed_observation(first, "2500", "1000"), typed_observation(second, "2000", "1200")
    after["accounts"][0][field] = value
    surface = Surface("offline", "observed", None, {"before": before, "after": after})
    result = run(first, second, surfaces=(surface,))
    assert result["state"] == "partial"
    assert result["surfaces"][-1]["reason"] == "projection_differs"


def test_debt_depeg_and_absent_position_comprehension():
    first, second = views()
    account = first.accounts[0]
    collateral, debt = account.legs
    after = replace(
        second,
        accounts=(
            replace(
                account,
                legs=(
                    replace(collateral, price_at=SECOND, price_known_at=SECOND),
                    replace(debt, price_usd="0.9", price_at=SECOND, price_known_at=SECOND),
                ),
            ),
        ),
    )
    result = run(first, after)
    assert result["current"]["after"]["accounts"][0]["debt"] == "900"
    change = result["changes"][0]
    assert change["drivers"] == ["valuation"]
    assert change["legs"][1] == {"side": "debt", "asset": "SYNTH-USD", "exposure_usd": "0", "valuation_usd": "-100", "change_usd": "-100"}
    assert result["current"]["after"]["market_liquidity"] == "market_liquidity_unobserved"
    missing = run(first, replace(after, accounts=()))
    assert missing["state"] == "partial"
    assert missing["changes"] == [
        {"deployment": "synthetic-comet", "account": "sample-account", "drivers": ["indeterminate"], "reason": "position_scope_changed"}
    ]


def test_risk_threshold_crossing_is_separate_from_market_liquidity():
    first, second = views()
    account = second.accounts[0]
    collateral, debt = account.legs
    after = replace(second, accounts=(replace(account, legs=(collateral, replace(debt, units="1700000000"))),))
    report = run(first, after)
    assert report["changes"][0]["risk"] == {
        "liquidation_limit_change_usd": "-400",
        "liquidatable_before": False,
        "liquidatable_after": True,
        "borrow_capacity_change": "-750",
        "capacity_asset": "SYNTH-USD",
    }
    assert report["current"]["after"]["market_liquidity"] == "market_liquidity_unobserved"
