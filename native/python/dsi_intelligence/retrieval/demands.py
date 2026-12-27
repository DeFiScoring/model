"""What a passage has to say before it can answer a question: a cause, an amount, a person, a date that was asked about.

answer_form() in question.py asks whether a passage has a number at all. This module asks whether it is a number that can be
the answer. Each demand reads the form of the question and the words of the passage. None of them can support an answer: a
passage that fails one is not evidence for this part, and the result says which demand nobody met.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import regex

from ..core.jsre import js
from .text import ignoring_case

_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_DATE = ignoring_case(
    rf"\b(?:{_DAY} (?:{_MONTHS})(?:,? \d{{4}})?|(?:{_MONTHS}) {_DAY}\b(?:,? \d{{4}})?|\d{{4}}-\d\d-\d\d|(?:{_MONTHS}) \d{{4}}|20\d\d)\b"
)
_CLOCK = ignoring_case(r"\b\d{1,2}:\d\d(?: ?UTC)?\b")
_WORD_NUMBER = (
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty(?:-\w+)?|half|hundred|thousand"
    r"|million"
)
_TIME_UNIT = r"(?:milli|micro)?(?:second|minute|hour|day|week|month|year|block|slot|epoch|round)s?"
_DURATION = ignoring_case(rf"\b(?:\d[\d.,]*|{_WORD_NUMBER}|a|an|few|several|every|each|per)[ -](?:\w+ )?{_TIME_UNIT}\b")
#: A name with a number is no amount: v3, audit 2, block 100.
_NUMBERED = ignoring_case(
    r"\bv\d+(?:\.\d+)*\b|\b(?:version|audit|phase|proposal|block|step|tier|epoch|round|section|issue|finding|chain|season) \d+\b"
)
_AMOUNT = ignoring_case(rf"\d|\b(?:{_WORD_NUMBER}|no|none|nothing|zero|all|whole|entire|quarter|third|double|twice)\b")
_CAUSE = ignoring_case(
    r"\bbecause\b|\bdue to\b|\bcaus(?:e|ed|es|ing)\b|\breasons?\b|\bso that\b|\bin order to\b|\bas a result\b|\bled to\b|\btherefore\b|\bowing to\b"
    r"|\bto (?:avoid|prevent|protect|reduce|keep|limit|stop|save|make|allow|let|give|match|cover|fix|simplify|speed|remove|raise|lower|help)\b"
    rf"|\bsince (?!\d|(?:{_MONTHS}|then|the (?:start|beginning|launch))\b)|\bafter (?:a|an|the|it|its|two|one|several)\b|\bresult(?:ed|s)? (?:in|from)\b"
    r"|\b(?:triggered|forced|blamed|traced|broke|crashed|failed|overflowed|ran out|was full|was wrong|too (?:many|few|slow|high|low|large|small|long|old))\b"
    r"|\bwhich (?:made|let|allowed|left|stopped)\b|\bso (?:the|a|an|it|they|no|each|every|one|that|we|all|only)\b"
    r"|\bmeant\b|\botherwise\b|\binstead of\b|\bwithout (?:this|that|it)\b"
)
#: Two capitals side by side that are no start of a sentence with an article or a preposition.
_PROPER = js(
    r"(?<![\p{L}] )(?<!\p{L})(?!(?:The|A|An|On|In|At|By|For|From|Since|After|Before|When|Each|Every|All|Its|This|That|If|Both|Only|Until|No)\b)"
    r"\p{Lu}\p{Ll}+(?: \p{Lu}\p{Ll}+)+|(?<=\p{Ll} )\p{Lu}\p{Ll}+(?: \p{Lu}\p{Ll}+)+", "u",
)

Test = Callable[[str], bool]


@dataclass(frozen=True, slots=True)
class Demand:
    #: Stands in the result when nobody met it, so a reader knows what to look for.
    kind: str
    met: Test


def _without(patterns: tuple[regex.Pattern[str], ...], text: str) -> str:
    for p in patterns:
        text = p.sub(" ", text)
    return text


def _amount(query: str, durations: bool) -> Test:
    drop = (_DATE, _CLOCK, _NUMBERED, *(() if durations else (_DURATION,)))
    # A number that the question itself gives is not its answer.
    own = {n.strip(".,") for n in regex.findall(r"\d[\d.,]*", _without((_DATE, _NUMBERED), query))}
    given = ignoring_case(rf"(?<![\d.,])(?:{'|'.join(map(regex.escape, sorted(own)))})(?![\d]|[.,]\d)") if own else None

    def met(text: str) -> bool:
        rest = _without(drop, text)
        return _AMOUNT.search(given.sub(" ", rest) if given else rest) is not None

    return met


_WHY = ignoring_case(
    r"^\W*why\b|\bwhy (?:did|does|do|was|were|is|are|has|have|had|can|could|would|should|we|the)\b|\bwhat (?:caused|led to|made|triggered)\b"
    r"|\b(?:reasons?|cause) (?:for|of|behind|why)\b|\broot cause\b"
)
_HOW_MUCH = ignoring_case(
    r"\bhow much\b(?! (?:longer|time|notice|later|earlier))|\bwhat (?:amount|sum|share|percentage|proportion|fraction|portion)\b"
    r"|\b(?:total|exact) (?:amount|cost|loss|value|sum)\b"
)
_HOW_LONG = ignoring_case(r"\bhow (?:long|often|frequently|soon|quickly|fast)\b|\bhow much (?:longer|time|notice|later|earlier)\b")
_SPAN = ignoring_case(
    rf"{_DURATION.pattern}|\b(?:daily|hourly|weekly|monthly|yearly|annually|quarterly|continuously|immediately|instantly|at once|until|forever|permanently)\b"
)
_NAME_OF = ignoring_case(
    r"\bnames? (?:of|and)\b|\bnamed?\b.{0,20}\b(?:people|persons?|members?|signers?|auditors?|engineers?)\b|\bwho exactly\b"
    r"|\bwhich (?:person|people|individuals?)\b|\bwhat(?:'s| is| was) the name\b"
)


def demands_of(query: str) -> list[Demand]:
    """What the answer to one part of a question has to contain."""
    out = []
    if _WHY.search(query):
        out.append(Demand("cause", lambda t: _CAUSE.search(t) is not None))
    if _HOW_LONG.search(query):
        out.append(Demand("duration", lambda t: _SPAN.search(t) is not None))
    elif _HOW_MUCH.search(query):
        out.append(Demand("amount", _amount(query, durations=False)))
    if _NAME_OF.search(query):
        out.append(Demand("name", lambda t: _PROPER.search(t) is not None))
    return out
