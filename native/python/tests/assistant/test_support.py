"""The fixed rules that compare a claim with its quote. The rows are those of the legacy tests."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from assistant.assistant_support import FIXTURES

from dsi_intelligence.assistant import support
from dsi_intelligence.assistant.claims import Passage
from dsi_intelligence.assistant.support import judge_support
from dsi_intelligence.assistant.values import normal_value, stated_values


def evidence(texts: Mapping[str, str], contested: bool = False) -> dict[str, Passage]:
    return {k: Passage(text, [x for x in texts if x != k] if contested else []) for k, text in texts.items()}


def judge(
    source: str, text: str, quote: str | None = None, *, cite: Sequence[str] = ("E1",), more: Mapping[str, str] | None = None, contested: bool = False,
    literal_needs_reader: bool | None = False,
) -> dict[str, Any]:
    """The legacy rows describe the rules without the reader for literal claims, so they run with that switch off."""
    claim = {"text": text, "quote": source if quote is None else quote, "evidence": list(cite)}
    return judge_support(claim, evidence({"E1": source, **(more or {})}, contested), literal_needs_reader=literal_needs_reader)


def reason(*a: Any, **k: Any) -> str | None:
    return judge(*a, **k).get("reason")


def verdict_is(want: str, source: str, text: str, quote: str | None = None) -> list[str]:
    r = judge(source, text, quote)
    assert r["verdict"] == want, f"{source} => {text}"
    return r["questions"]


@pytest.mark.parametrize(("want", "source", "text"), [
    ("negation_left_out", "This figure is not a score of the protocol's health.", "This figure shows the protocol's health."),
    ("other_chain", "The pool on Base holds the reserve.", "The pool on Arbitrum holds the reserve."),
    ("chain_not_in_evidence", "The pool holds the reserve.", "The Polygon pool holds the reserve."),
    ("testnet_left_out", "The router was tried on Base Sepolia.", "The router was tried on Base."),
    ("other_version", "The v2 market has 3 assets.", "The v3 market has 3 assets."),
    ("address_not_in_evidence", "The router is 0xaaaaaa.", "The router is 0xabcdef."),
    ("past_state_shown_as_present", "The endpoint was removed in the spring.", "The endpoint returns positions."),
    ("time_direction_differs", "The grant runs until 2026-03-01.", "The grant runs from 2026-03-01."),
    ("date_not_in_evidence", "The parameter changed on 2026-03-01.", "The parameter changed in March 2025 and again on 2026-03-01."),
    ("order_of_dates_is_wrong", "Dates: 2026-03-01 and 2026-02-01.", "The change of 2026-03-01 came before 2026-02-01."),
    ("unit_differs", "const delay_ms = 300;", "The delay is 300 seconds."),
    ("unit_differs", "The fee is 30 bps.", "The fee is 30%."),
    ("comparison_is_wrong", "Limits: 200 and 300.", "The limit of 200 is higher than 300."),
    ("comparison_is_wrong", "The limit went from 200 to 300.", "The limit fell from 200 to 300."),
    ("cause_not_in_evidence", "Volume fell in the week of the upgrade.", "The upgrade caused the fall in volume."),
    ("assurance_overstated", "The audit covered two contracts.", "The contracts are secure."),
    ("assurance_overstated", "The suite has 40 tests.", "The code was audited."),
    ("model_ability_not_in_evidence", "The model reads text.", "The model detects reentrancy bugs."),
    ("live_state_not_shown_by_source", "routes: [quote, swap]", "Users can swap on this route."),
])
def test_a_wrong_conclusion_from_a_genuine_quote_is_withheld(want: str, source: str, text: str) -> None:
    had = reason(source, text)
    # The date rule for the month runs on the numbers first.
    assert had == want or (want == "date_not_in_evidence" and had == "unsupported_number")


def test_two_sources_that_disagree_have_to_be_shown_as_disagreeing() -> None:
    o: dict[str, Any] = {"more": {"E2": "A later study finds no effect."}, "contested": True}
    one = "One study finds an effect."
    assert reason(one, "Studies find an effect.", one, **o) == "one_sided_claim"
    assert reason(one, "Studies find an effect.", one, **o, cite=["E1", "E2"]) == "disagreement_not_stated"
    said = judge(one, "One study finds an effect, while a later one disagrees.", one, **o, cite=["E1", "E2"])
    assert said["verdict"] == "needs_review" and "sources_disagree" in said["questions"]


def test_only_a_whole_repeated_statement_or_an_assigned_value_counts_as_literal() -> None:
    verdict_is("literal", "The limit is 300 seconds. It can change.", "The limit is 300 seconds.", "The limit is 300 seconds")
    verdict_is("literal", "const ttl_s = 300;", "`ttl_s` is 300.")
    verdict_is("literal", "const TTL = 24 * 60 * 60; // 86400", "`TTL` is 86400.")
    # The same words out of their condition say something else.
    verdict_is("needs_review", "If the oracle stops, the pool is drained.", "The pool is drained.", "the pool is drained")
    verdict_is("needs_review", "The audit found no critical issues in two files.", "The audit found no critical issues.", "The audit found no critical issues")
    verdict_is("needs_review", "ttl_s = 300;\nttl_s = 900;", "`ttl_s` is 300.", "ttl_s = 300;")
    verdict_is("needs_review", "The keeper pays the vault.", "The vault pays the keeper.")
    assert "condition_or_doubt_left_out" in judge("The fee may rise on Base.", "The fee will rise.", "The fee may rise on Base")["questions"]


def test_values_are_found_where_a_line_states_them_and_nowhere_else() -> None:
    def at(text: str, name: str = "ttl_s") -> list[list[Any]]:
        return [[v["line"], v["value"]] for v in stated_values(text.encode(), name)]

    assert at('ttl_s = 300\n"ttl_s": 0x10,\n`ttl_s` is 5 and\nttl_s: "a b"') == [[1, "300"], [2, "16"], [3, "5"], [4, '"a b"']]
    for t in ("if (ttl_s === 300)", "ttl_s = base + 1", "ttl_s = 300 + x", "other_ttl_s = 300", "ttl_s: number", "x.ttl_s = 3", "ttl_s is not 300"):
        assert at(t) == [], t
    assert [normal_value(x) for x in ("86_400", "24*60*60", "1e3", "10n", "1.50", "x")] == ["86400", "86400", "1000", "10", "1.5", None]
    assert normal_value(str(2**256 - 1)) == str(2**256 - 1)


def _verdicts(name: str) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    given = json.loads((FIXTURES / f"claim-cases.{name}.json").read_text("utf-8"))
    n = {label: {"withheld": 0, "needs_review": 0, "literal": 0} for label in ("supported", "unsupported")}
    for c in given["cases"]:
        against = {k: [x for pair in c.get("contested", []) if k in pair for x in pair if x != k] for k in c["evidence"]}
        n[c["label"]][judge_support(c["claim"], {k: Passage(t, against[k]) for k, t in c["evidence"].items()}, literal_needs_reader=False)["verdict"]] += 1
    return n, given["first_run"]


def _not_worse(name: str) -> None:
    n, first_run = _verdicts(name)
    assert n["unsupported"]["literal"] == 0
    assert n["unsupported"]["withheld"] >= first_run["unsupported"]["withheld"], n
    assert n["supported"]["withheld"] <= first_run["supported"]["withheld"], n


def test_the_set_written_by_someone_else_keeps_its_result() -> None:
    _not_worse("v1")


@pytest.mark.parametrize("name", ["v2", "v3"])
def test_later_rules_do_not_fall_behind_the_first_run_on_the_second_and_third_set(name: str) -> None:
    _not_worse(name)


def test_the_time_to_judge_grows_with_the_text_not_faster() -> None:
    line = "The reserve factor of the market is 1000 bps on Base since 2026-01-01, unless the owner changes it. "

    def took(k: int) -> float:
        source, t = line * k, time.perf_counter()
        for _ in range(20):
            judge(source, "The reserve factor is 1000 bps on Base.", line.strip())
        return (time.perf_counter() - t) * 1000

    took(50)
    one, two = min(took(100) for _ in range(3)), min(took(200) for _ in range(3))
    assert two < one * 5 + 20, f"{one} ms, then {two} ms"


@pytest.mark.parametrize(("source", "right", "wrong", "why"), [
    ("Logs are kept for 14 days.", "Logs are kept for two weeks.", "Logs are kept for three weeks.", "unsupported_number"),
    ("const POLL_MS = 5000;", "The poll runs every 5 seconds.", "The poll runs every 5000 seconds.", "unit_differs"),
    ("The fee is 15 bps.", "The fee is 0.15%.", "The fee is 1.5%.", "unsupported_number"),
    ("memory: 2048Mi", "The worker gets 2 GiB of memory.", "The worker gets 4 GiB of memory.", "unsupported_number"),
    ("Amounts are base units with 6 decimals. amount = 250000000", "The amount is 250 USDC.", "The amount is 250,000,000 USDC.", "scale_not_applied"),
    ("Inflow, USD thousands\n| W19 | 7,310 |", "The inflow was $7,310,000.", "The inflow was $7,310.", "scale_not_applied"),
    ("The cap went from 140,000 to 120,000.", "The cap fell by 20,000.", "The cap fell by 30,000.", "unsupported_number"),
    ("Use rose from 40% to 50%.", "Use rose by 10 percentage points.", "Use rose by 10 percent.", "unsupported_number"),
    ("The vault holds 4,213,000 USD.", "The vault holds 4.2 million USD.", "The vault holds 4.3 million USD.", "unsupported_number"),
    ("Updates stop at 13:42 UTC and resume at 15:07 UTC.", "Updates were off for 85 minutes.", "Updates were off for 95 minutes.", "unsupported_number"),
    ("Fees accrue at 0.02% per day.", "Fees accrue at 0.02% each day.", "Fees accrue at 0.02% per year.", "unit_differs"),
    ("wstETH market: cap 9,000 WETH\nrETH market: cap 2,500 WETH", "The rETH market has a cap of 2,500 WETH.", "The rETH market has a cap of 9,000 WETH.",
     "number_belongs_to_another_row"),
    ("About 3,200 swaps ran.", "About 3,200 swaps ran in total.", "Exactly 3,200 swaps ran.", "precision_overstated"),
    ("The delay is at least 24 hours.", "The delay is at least one day.", "The delay is at most 24 hours.", "bound_differs"),
    ("// const POLL_S = 15;\nconst POLL_S = 40;", None, "The poll runs every 15 seconds.", "source_shows_another_value"),
])
def test_a_converted_number_goes_to_the_reader_and_a_wrong_one_is_withheld(source: str, right: str | None, wrong: str, why: str) -> None:
    quote = source.split("\n")[-1]
    if right:
        r = judge(source, right, quote)
        assert (r["verdict"], r.get("reason")) == ("needs_review", None)
    other = {"source_shows_another_value": "const POLL_S = 15;", "number_belongs_to_another_row": source.split("\n")[0]}
    assert reason(source, wrong, other.get(why, quote)) == why


@pytest.mark.parametrize(("want", "source", "text"), [
    (None, "The change was announced on 2026-03-01.", "The change was announced on 1 March 2026."),
    ("date_not_in_evidence", "The change was announced on 2026-03-01.", "The change was announced on 3 January 2026."),
    ("date_has_another_role", "The change was announced on 2026-03-01.", "The change takes effect on 2026-03-01."),
    ("time_direction_differs", "Withdrawals stayed paused until block 18,200,000.", "Withdrawals are paused since block 18,200,000."),
    (None, "The window opens at 14:00 UTC.", "The window opens at 16:00 CEST."),
    ("time_of_day_differs", "The window opens at 14:00 UTC.", "The window opens at 14:00 CEST."),
    (None, "Fixed in 1.4.0.", "This was fixed in version 1.4."),
    ("other_version", "Fixed in 1.4.0.", "This was fixed in version 1.4.2."),
    (None, f"The router is 0x12ab{'0' * 32}9fcd.", "The router is 0x12ab…9fcd."),
    ("address_not_in_evidence", f"The router is 0x12ab{'0' * 32}9fcd.", "The router is 0x12ab…9fce."),
])
def test_dates_clock_times_versions_and_short_addresses_are_compared_by_value(want: str | None, source: str, text: str) -> None:
    assert reason(source, text) == want


def test_the_three_wrong_conclusions_of_the_independent_review_are_never_settled_by_a_rule() -> None:
    assert reason("enabled: false", "The route serves customers today.") == "live_state_not_shown_by_source"
    assert reason("enabled: false", "The protocol is safe for depositors.") == "assurance_overstated"
    assert judge("a cache failure returns null", "A cache failure never returns null.")["verdict"] == "needs_review"


OPEN, PAYS = "`swap_open` is true.", "The vault pays out every hour."


@pytest.mark.parametrize(("source", "text", "quote"), [
    ("// swap_open = true", OPEN, "swap_open = true"), ("# swap_open: true\nother: 1", OPEN, "swap_open: true"), ("/* swap_open = true */", OPEN, "swap_open = true"),
    ("const a = 1; // swap_open = true", OPEN, "swap_open = true"), (f"## Rejected ideas\n\n- {PAYS}", PAYS, PAYS), (f"## Rejected ideas\n\n{PAYS}", PAYS, PAYS),
    (f"It is false that:\n{PAYS}", PAYS, PAYS), (f"It is false that: {PAYS}", PAYS, PAYS), (f"The next sentence is wrong. {PAYS}", PAYS, PAYS),
])
def test_a_statement_whose_surroundings_can_turn_it_around_is_never_literal(source: str, text: str, quote: str) -> None:
    assert judge(source, text, quote)["verdict"] != "literal"
    verdict_is("literal", f"## Payouts\n\n{PAYS} It keeps a reserve.", PAYS, PAYS)
    verdict_is("literal", "// set by hand\nconst swap_open = true;", OPEN, "swap_open = true")


def test_a_value_in_a_string_or_among_old_values_and_any_statement_about_safety_goes_to_a_reader() -> None:
    verdict_is("needs_review", "const FIXTURE = `\nswap_open = true\n`;", OPEN, "swap_open = true")
    verdict_is("needs_review", "write('swap_open = true');", OPEN, "swap_open = true")
    verdict_is("needs_review", "Old values:\n\nttl_s = 300", "`ttl_s` is 300.", "ttl_s = 300")
    verdict_is("needs_review", "## Old values\n\nttl_s = 300", "`ttl_s` is 300.", "ttl_s = 300")
    for s in ("The pool is safe to use.", "The contracts were audited in May."):
        verdict_is("needs_review", s, s, s)
    verdict_is("literal", 'Old values:\nttl_s: none\n\nmode = "fast"', '`mode` is "fast".', 'mode = "fast"')
    verdict_is("needs_review", "const a = 'ttl_s = 200'; const ttl_s = 300;", "`ttl_s` is 300.", "const ttl_s = 300;")


def test_a_sign_a_bound_a_unit_or_a_retraction_is_never_lost_on_the_way_to_literal() -> None:
    five, minus, cap = "The balance change is 5 units.", "The balance change is -5 units.", "The cap is 5 units."
    for s in ("-5", "\u22125", "> 5", "~5", "\u2264 5", "&gt; 5", "+-5"):
        verdict_is("needs_review", f"The balance change is {s} units.", five)
    assert "sign_or_bound_differs" in verdict_is("needs_review", minus, five)
    verdict_is("literal", minus, minus)
    verdict_is("needs_review", "The cap is 5 mUSD.", "The cap is 5 MUSD.")
    verdict_is("withheld", "The result is 2**3 units.", "The result is 23 units.")
    for s in (
        f"The next sentence is outdated. {cap}", f"{cap} This is no longer true.", f"{cap} But only on weekends.", f"{cap} It was changed in May.",
        "it is wrong to say\nthe cap is 5 units.", "The cap is 5 units",
    ):
        verdict_is("needs_review", s, cap, "cap is 5 units")
    assert "words_not_in_source" in verdict_is("needs_review", 'route_mode = "fixture"', "Customers already trade through this route.")


def test_a_value_counts_as_literal_only_on_a_line_that_does_nothing_but_set_it() -> None:
    def check(want: str, source: str, text: str = "`CAP_X` is 5.") -> None:
        verdict_is(want, source, text, next(x for x in source.split("\n") if "CAP_X" in x).strip())

    for s in (
        "if (isTest) CAP_X = 5;", "let CAP_X = 5;", "let CAP_X = 5; CAP_X += 10;", "const CAP_X = 5 minutes", "CAP_X = 5 minutes", "CAP_X = 5;",
        "if (isTest) {\n  CAP_X = 5\n}", "if isTest:\n  CAP_X = 5", "[test]\nCAP_X = 5", "staging:\n  CAP_X: 5", "limits:\n  dev:\n    CAP_X: 5", "  CAP_X: 5",
        "CAP_X = 5\nCAP_X++", "CAP_X = 5\nCAP_X = 5", "const s = `\nCAP_X = 5\n`;", "const t = `\nCAP_X = 5", "// only for tests\nx ? y : z\nCAP_X = -5",
        "return { CAP_X: 5 };",
    ):
        check("needs_review", s)
    for s in (
        "CAP_X = 5", "const CAP_X = 5;", "export const CAP_X = 5;", "[limits]\nCAP_X = 5", "limits:\n  CAP_X: 5",
        '{\n  "limits": {\n    "CAP_X": 5\n  }\n}',
    ):
        check("literal", s)
    check("literal", "CAP_X = -5", "`CAP_X` is -5.")


def test_a_question_a_note_a_fragment_or_a_comment_beside_a_statement_sends_it_to_a_reader() -> None:
    is_open = "Withdrawals are open."
    for s in (
        f"Is it true? {is_open} No.", f"Is it true? {is_open}", f"{is_open} No.", f"TODO: write that. {is_open}", f"Myth. {is_open}",
        f"Some say this: it works well. {is_open}", f"Some say this:\n\n{is_open}", f"Is it true?\n\n{is_open}",
    ):
        verdict_is("needs_review", s, is_open, is_open)
    for s in (
        "// Example, do not use\nlimit: 5", "# example\nlimit: 5", "/* old */\nlimit: 5", "limit: 5 // only for tests", "limit: 5 # not used",
        "limit: 5\n// limit is overridden by the environment", "/* Limit comes from the host */\nlimit: 5",
    ):
        verdict_is("needs_review", s, "`limit` is 5.", "limit: 5")
    for s in (is_open, f"The vault is on Base. {is_open} Fees are paid daily.", f"Is it true?\n\nWe looked.\n\n{is_open}"):
        verdict_is("literal", s, is_open, is_open)
    verdict_is("literal", "// set by hand\nlimit: 5", "`limit` is 5.", "limit: 5")


# --- the one deliberate difference from the legacy ------------------------------------------------------------------------

LITERAL = [
    ("The limit is 300 seconds. It can change.", "The limit is 300 seconds.", "The limit is 300 seconds"), ("const ttl_s = 300;", "`ttl_s` is 300.", None),
    ("The 😀 cap is 5 units.", "The 😀 cap is 5 units.", None),
]


@pytest.mark.parametrize(("source", "text", "quote"), LITERAL)
def test_a_literal_claim_needs_a_reader_unless_the_caller_turns_that_off(source: str, text: str, quote: str | None) -> None:
    assert support.LITERAL_NEEDS_READER is True
    for on in (None, True):
        assert judge(source, text, quote, literal_needs_reader=on) == {"verdict": "needs_review", "questions": ["literal_not_read"]}
    assert judge(source, text, quote, literal_needs_reader=False) == {"verdict": "literal", "questions": []}


def test_the_module_switch_is_the_default_and_changes_nothing_but_literal_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    source, text, quote = LITERAL[0]
    monkeypatch.setattr(support, "LITERAL_NEEDS_READER", False)
    assert judge(source, text, quote, literal_needs_reader=None)["verdict"] == "literal"
    monkeypatch.undo()
    for name in ("v1", "v2", "v3"):
        for c in json.loads((FIXTURES / f"claim-cases.{name}.json").read_text("utf-8"))["cases"]:
            ev = evidence(c["evidence"])
            off, on = (judge_support(c["claim"], ev, literal_needs_reader=x) for x in (False, True))
            assert on == (off if off["verdict"] != "literal" else {"verdict": "needs_review", "questions": ["literal_not_read"]})
