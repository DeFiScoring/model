"""Says for each sentence what stands behind it: observed evidence, a simulated outcome, a statistical estimate or an exact calculation (#270).

The mark follows from the evidence that the sentence cites. A model is never asked for it. A sentence whose own words claim
another mark is withheld. The words are a fixed list, so a careful paraphrase passes, but it still carries the right mark.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ...assistant.patterns import rx, units

Json = dict[str, Any]
MARKS: Mapping[str, str] = {
    "observed": "It was read in a cited record or document. That does not make the document right.",
    "calculated": "A deterministic tool calculated it from admitted records.",
    "simulated": "It is what a tool found for an assumed case. It did not happen.",
    "estimated": "A statistical method or a detector inferred it. It can be wrong when every input is right.",
}
#: The longest matching name counts. A method that nobody has placed here gets no mark, so its sentences are withheld.
_NATURE = {
    "assurance.": "calculated", "bridge.": "calculated", "chain.": "calculated", "exposure.": "calculated", "governance.": "calculated",
    "lending.": "calculated", "oracle.": "calculated", "exposure.factor_loss": "simulated", "liquidity.": "simulated", "stress.": "simulated",
    "anomaly.": "estimated", "lab.": "estimated",
}
_AS_FACT = rx(r"\b(?:actual(?:ly)?|really|in fact|exact(?:ly)?|measured|realized|realised|happened|occurred|confirmed|certainly)\b", "i")
_AS_SIMULATED = rx(r"\b(?:scenarios?|simulat\w+|hypothetical\w*)\b", "i")
_AS_ESTIMATED = rx(r"\b(?:estimat\w+|statistical\w*|probab\w+|likely)\b", "i")
_WRONG = {
    "observed": (_AS_SIMULATED, _AS_ESTIMATED), "calculated": (_AS_SIMULATED, _AS_ESTIMATED), "simulated": (_AS_FACT, _AS_ESTIMATED),
    "estimated": (_AS_FACT, _AS_SIMULATED),
}


def nature(method: str) -> str | None:
    names = [n for n in _NATURE if method == n or (n.endswith(".") and method.startswith(n))]
    return _NATURE[max(names, key=len)] if names else None


def _of_result(kind: str, receipt: Mapping[str, Any]) -> str | None:
    found = nature(receipt["method"])
    # An exact calculation over an assumption, or one that the sentence itself calls a scenario, is what would be and not what is.
    return "simulated" if found == "calculated" and (receipt["basis"] == "scenario" or kind == "scenario_result") else found


def mark_of(claim: Mapping[str, Any], kind: str, used: Sequence[Json], receipts: Mapping[str, Json]) -> tuple[str | None, str | None]:
    """(mark, None) or (None, why the sentence is withheld).

    used: the evidence records that it cites. receipts: of the tool results, by evidence ID.
    """
    marks = {_of_result(kind, receipts[x["id"]]) if x["id"] in receipts else None for x in used if x["kind"] == "computation"}
    if None in marks:
        return None, "result_of_unknown_nature"
    if len(marks & {"simulated", "estimated"}) == 2:
        return None, "simulation_mixed_with_estimate"
    # Beside a figure or a passage, the more doubtful origin counts.
    mark = next((m for m in ("estimated", "simulated", "calculated") if m in marks), "observed")
    text, quote = units(claim["text"]), units(claim["quote"])
    # A source may itself speak of an estimate. Its words are then in the quote.
    if any({m[0].lower() for m in rule.finditer(text)} - {m[0].lower() for m in rule.finditer(quote)} for rule in _WRONG[mark]):
        return None, "wording_contradicts_the_mark"
    return mark, None
