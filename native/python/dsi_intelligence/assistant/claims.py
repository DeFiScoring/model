"""Checks each model claim against its cited evidence. No check here asks a model.

A pass means: the evidence exists, the quote is in it, every code name in the claim is in it, and every number is in it
or follows from it. It does not prove that the claim follows from the quote. A reader still has to judge that.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .dates import days, mask_compared
from .patterns import literal, made, rx, squash, stands_alone, units
from .quantities import Source, number_check

_CODE_NAME = rx(r"`([^`]+)`|\b([a-z]+(?:_[a-z0-9]+)+|[A-Z]+(?:_[A-Z0-9]+)+|[a-z]+(?:[A-Z][a-z0-9]*)+|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)\b")
_UNIT_NAME = rx(r"^(?:[KMGT]iB|kWh|[mk]Wh|GWei|USDe?)$")
_LIVE = rx(
    r"\b(?:live|deployed|deployments?|(?:in|on|to|for) prod(?:uction)?|production-ready|launched|shipped|released to (?:users|customers)"
    r"|(?:currently|now|already|actively) (?:running|serving|enabled|active)|up and running)\b", "i")
# The only accepted way to mention a live state is to deny it directly.
_NOT_LIVE = rx(r"\b(?:not|never|isn't|aren't)(?: (?:yet|currently|now))? (?:live|deployed|in production|launched|shipped)\b", "i")
_NEGATION = rx(r"\b(?:no|not|never|\w+n't|without|cannot|neither|nor|false|untrue|wrong|incorrect|doubt|deny|denies|only|until)\b", "i")
# `name` is true, live_route = null, "name" field is currently false. Up to two words may stand before the value.
_VALUE = rx(
    r"(?:[`\"]([\w.]+)[`\"]|\b([a-z]+(?:_[a-z0-9]+)+|[a-z]+(?:[A-Z][a-z0-9]*)+))(?: (?:field|flag|value|property))?"
    r"\s*(?:is|are|was|equals|=+|:)\s*((?:\w+\s+){0,2}?)`?(true|false|null)\b")
_SCORE = rx(r"\b(?:scor(?:es?|ed|ing)|grad(?:es?|ed|ing)|rat(?:ed|ings?)|probabilit(?:y|ies)|likelihood|risk level)\b", "i")
_DENIES, _DIGIT = rx(r"\b(?:not|never)\b"), rx(r"\d")


@dataclass(slots=True)
class Passage:
    """One piece of evidence as the rules see it. `contested` names the passages that say something else."""

    text: str
    contested: list[str]
    unchecked: bool = False


@dataclass(slots=True)
class Reading:
    """A claim with its passages, in the units() form that the rules count in."""

    raw: str
    text: str
    quote: str
    passages: list[str]
    body: str
    source: Source
    numbers: tuple[str | None, list[str]]  # what number_check() said about `raw`


def _holds(text: str, name: str) -> bool:
    """Finds a whole name, so `route` does not match inside `route_disabled`."""
    return stands_alone(text, name, more="$", before=_touches(name[0]), after=_touches(name[-1]))


def _touches(c: str) -> bool:
    return c.isascii() and (c.isalnum() or c in "_$")


def _asserts_live(text: str) -> bool:
    """True for any mention of a live state that is not a plain denial, such as "is not live"."""
    rest = _NOT_LIVE.sub(" ", text)
    # A second negation can turn the denial around: "it is wrong that this is not live".
    return _LIVE.search(rest) is not None or (rest != text and _NEGATION.search(rest) is not None)


def _contradicts(raw: str, body: str) -> bool:
    """The claim gives a name true, false or null, and the source does not assign that."""
    for m in _VALUE.finditer(raw):
        # An assignment shows a value. A comparison such as === does not.
        shown = rf"(?<![\w$]){literal(m[1] or m[2])}(?![\w$])[\"'`]?\s*(?::|=(?![=>]))\s*"
        stated = made(rf"{shown}{m[4]}\b").search(body) is not None
        if _DENIES.search(m[3]):
            if stated or not made(rf"{shown}\S").search(body):
                return True
        elif not stated:
            return True
    return False


def read_claim(claim: Mapping[str, Any], evidence: Mapping[str, Passage]) -> tuple[str | None, Reading | None]:
    """The first rules. Returns (reason to withhold, None) or (None, what the later rules need)."""
    cited: Sequence[Passage | None] = [evidence.get(label) for label in claim["evidence"]]
    if not cited or any(e is None for e in cited):
        return "unknown_evidence", None
    passages = [units(e.text) for e in cited if e]
    quote, raw = squash(units(claim["quote"])), units(claim["text"])
    if len(quote) < 8 or not any(quote in squash(p) for p in passages):
        return "quote_not_in_evidence", None
    # Source code cannot show what is running, so an affirmative statement about it is never supported.
    if _asserts_live(raw):
        return "live_state_not_shown_by_source", None
    if _SCORE.search(raw):
        return "score_not_authorized", None
    body = "\n".join(passages)
    source = Source(quote=quote, cited=body, mask=mask_compared, days=days(quote))
    numbers = number_check(raw, source)
    if numbers[0]:
        return numbers[0], None
    for m in _CODE_NAME.finditer(raw):
        if not (m[2] and _UNIT_NAME.search(m[2])) and not _holds(body, m[1] or m[2]):
            return "unsupported_code_name", None
    if _contradicts(raw, body):
        return "source_shows_another_value", None
    # When admitted sources disagree, a claim has to show both sides.
    if any(label not in claim["evidence"] for e in cited if e for label in e.contested):
        return "one_sided_claim", None
    return None, Reading(raw=raw, text=squash(raw), quote=quote, passages=passages, body=body, source=source, numbers=numbers)


def claim_problem(claim: Mapping[str, Any], evidence: Mapping[str, Passage]) -> str | None:
    """None when no rule here speaks against the claim, or a reason code."""
    return read_claim(claim, evidence)[0]


def note_allowed(text: str) -> bool:
    """Notes have no evidence, so a note that states a number or a live state is withheld."""
    s = units(text)
    return not _DIGIT.search(s) and not _asserts_live(s) and not _SCORE.search(s)
