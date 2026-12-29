"""Rules for the claims of a specialist, on top of those of ask(). A claim that breaks one is withheld.

They are fixed word lists and evidence rules. They catch plain cases. A careful paraphrase passes, and the label of the
claim still sends it to a person.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ...assistant.patterns import rx, units

Json = dict[str, Any]
_ADVICE = rx(
    r"\b(?:you|users?|investors?|depositors?|holders?|we|one) (?:should|ought to|must|may want to|can safely)\b"
    r"|\b(?:recommend\w*|advis(?:e|es|ed|able)|worth (?:buying|holding|depositing)|good (?:entry|time to)|safe to (?:use|deposit|hold|invest|borrow|lend))\b"
    r"|\b(?:buy|sell|deposit|withdraw|borrow|exit) (?:now|before|immediately)\b", "i")
_WEAKNESS = rx(
    r"\b(?:vulnerab\w+|exploit\w*|re-?entran\w+|attack(?:er|ers|able)?|backdoor\w*|rug ?pull\w*|drain(?:ed|s|able|ing)?|insecure|malicious"
    r"|(?:can|could|might|may) (?:be )?(?:stolen|steal|hacked|bypass\w*|manipulat\w+))\b", "i")
_FORECAST = rx(r"\b(?:will|shall|going to|is expected to|are expected to|is likely to|are likely to|forecasts?|predict\w*)\b", "i")
_SCENARIO = rx(r"\b(?:scenarios?|simulat\w+|estimat\w+|experiments?|assum\w+|hypothetical\w*|under (?:a|the|this) (?:shock|stress))\b", "i")
_INCOMPLETE = rx(r"\b(?:incomplete|partial(?:ly)?|not complete|only (?:a )?part|missing|unknown|stale|outdated|invalid)\b", "i")
_CAUSE = rx(r"\b(?:insiders?|the team|founders?|employees?|hackers?|stole|theft|fraud\w*|criminal\w*)\b", "i")
_RETURN = rx(r"\b(?:returns?|profit\w*|yields?|earn\w*|outperform\w*|alpha|pays? off)\b", "i")
_FIGURE = rx(r"(?<![\w.])\d+(?:[.,]\d+)*")


def _computed(used: Sequence[Json]) -> bool:
    return any(x["kind"] == "computation" for x in used)


def _type_problem(kind: str, text: str, used: Sequence[Json], about: Mapping[str, Json]) -> str | None:
    """used: the evidence records that the claim cites. about: what is known of each passage, by evidence ID."""
    if kind in ("computed_figure", "scenario_result", "classification") and not _computed(used):
        return "figure_without_tool_result"
    if kind == "scenario_result" and not _SCENARIO.search(text):
        return "scenario_not_named"
    if kind == "chain_state" and not any(about.get(x["id"], {}).get("finality") == "finalized" for x in used):
        return "chain_state_without_finalized_evidence"
    if kind == "reported_finding" and not any(x["trust"] in ("reviewed", "deterministic") and x["kind"] != "computation" for x in used):
        return "finding_without_reviewed_source"
    if kind == "disagreement" and len(used) < 2:
        return "one_sided_claim"
    # A tool result has its own types, so that nobody reads a computed value as the statement of a source.
    if kind == "source_statement" and _computed(used):
        return "tool_result_called_a_source"
    return None


def _numbers(s: str) -> set[str]:
    return {m[0].replace(",", "") for m in _FIGURE.finditer(s)}


def guard(
    claim: Json, kind: str | None, allowed: Sequence[str], used: Sequence[Json], about: Mapping[str, Json], computed: str, results: Sequence[Json] = (),
) -> str | None:
    """Why a claim that passed ask() is withheld for this specialist, or None.

    computed: the figures of the tool results that it cites. results: their receipts.
    """
    text = units(claim["text"])
    if kind is None or kind not in allowed:
        return "claim_type_not_allowed"
    if _ADVICE.search(text):
        return "financial_advice"
    if _WEAKNESS.search(text) and (kind != "reported_finding" or not _WEAKNESS.search(units(claim["quote"]))):
        return "speculative_weakness"
    if _CAUSE.search(text) and (kind != "reported_finding" or not _CAUSE.search(units(claim["quote"]))):
        return "unsupported_attribution"
    if _FORECAST.search(text) and kind != "scenario_result" and not _FORECAST.search(units(claim["quote"])):
        return "forecast_as_fact"
    if why := _type_problem(kind, text, used, about):
        return why
    if any(r["status"] == "partial" for r in results) and not _INCOMPLETE.search(text):
        return "incomplete_result_not_named"
    if any(r["method"].startswith("lab.") for r in results) and _RETURN.search(text):
        return "estimate_called_a_return"
    if any(r["basis"] == "scenario" for r in results) and not _SCENARIO.search(text):
        return "scenario_not_named"
    # ask() accepts a number that any cited passage holds. Beside a tool result, prose must not replace the figure of the tool.
    if kind in ("computed_figure", "scenario_result", "classification") and not _numbers(text) <= _numbers(units(computed)):
        return "figure_differs_from_tool_result"
    return None
