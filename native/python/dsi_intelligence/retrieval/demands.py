"""What a passage has to say before it can answer a question: a cause, an amount, a name, or the property that was asked about.

A passage can share every other word with a question and still not answer it. "What fee does the bridge charge?" is not answered
by a text about the bridge that has no fee. So each demand looks for one sentence that names the thing asked for and holds the
right kind of value. The demands come from the form of the question alone. None of them can support an answer: a passage that
fails one is not evidence for this part, and the result says which demand nobody met.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import regex

from ..core.jsre import js
from .rank import unique_words, words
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
_NOTHING = r"no (?:funds|money|loss(?:es)?|tokens|fees?|charge|cost|cap|limit|penalty|interest)"
_AMOUNT = ignoring_case(rf"\d|\b(?:{_WORD_NUMBER}|none|nothing|zero|{_NOTHING}|quarter|third|double|twice)\b")
_CAUSE = ignoring_case(
    r"\bbecause\b|\bdue to\b|\bcaus(?:e|ed|es|ing)\b|\breasons?\b|\bso that\b|\bin order to\b|\bas a result\b|\bled to\b|\btherefore\b|\bowing to\b"
    r"|\bto (?:avoid|prevent|protect|reduce|keep|limit|stop|save|make|allow|let|give|match|cover|fix|simplify|speed|remove|raise|lower|help)\b"
    rf"|\bsince (?!\d|(?:{_MONTHS}|then|the (?:start|beginning|launch))\b)|\bafter (?:a|an|the|it|its|two|one|several)\b|\bresult(?:ed|s)? (?:in|from)\b"
    r"|\b(?:triggered|forced|blamed|traced|broke|crashed|failed|overflowed|ran out|was full|was wrong|too (?:many|few|slow|high|low|large|small|long|old))\b"
    r"|\bwhich (?:made|let|allowed|left|stopped)\b|, so\b|\bso (?:the|a|an|it|they|no|each|every|one|that|we|all|only)\b"
    r"|\bmeant\b|\botherwise\b|\binstead of\b|\bwithout (?:this|that|it)\b"
)
_UNKNOWN = ignoring_case(
    r"\b(?:no|not|never|nobody|without)\b.{0,40}\b(?:cause|reason|explanation|explained?|why)\b|\b(?:cause|reason)s? (?:is|was|are|were|remains?) (?:un|not )"
)
_CAPITAL = js(r"(?<![\p{L}\p{N}_])\p{Lu}[\p{L}\p{N}]+", "u")
_NO_NAME = "The|A|An|On|In|At|By|For|From|Since|After|Before|When|Each|Every|All|Its|This|That|If|Both|Only|Until|No"
_FULL_NAME = js(rf"(?<![\p{{L}}\p{{N}}_])(?!(?:{_NO_NAME})\b)\p{{Lu}}\p{{Ll}}+ \p{{Lu}}\p{{Ll}}+", "u")
_MONTH = ignoring_case(f"^(?:{_MONTHS}|UTC)$")
_SENTENCES = js(r"(?<=[.!?])\s+")
#: Words for one property. A question can use one of them and a source another.
_CAPS = frozenset(words("cap caps limit limits maximum max ceiling most"))
_PROPERTIES = (_CAPS, *(frozenset(words(x)) for x in (
    "fee fees charge charges charged cost costs pay pays paid", "price prices priced", "interest rate rates yield apr apy earn earns",
    "bonus discount premium incentive", "reward rewards bounty paid payout compensation salary pay", "delay wait waiting timelock period window notice",
    "quorum turnout participation threshold", "bond deposit stake post posting lock locked", "penalty slash slashed slashing fine loses",
    "reserve reserves backing buffer",
)))
#: The value of these is an amount.
_MONEY = frozenset(words(
    "fee charge cost pay paid price interest rate cap limit bonus discount premium reward bounty payout compensation salary quorum threshold bond stake"
    " penalty yield apr apy"
))
_MONTH_NAME = js(rf"\b(?:{_MONTHS})\b", "u")
_UP_TO = ignoring_case(r"\bup to\b|\bat most\b|\b(?:no|not) more than\b")
_ASKED_PROPERTY = js(r"\b(?:what|which|how (?:much|high|large|big|many))\b((?:\W+[\p{L}\p{N}-]+){1,6})", "iu")
#: Up to here the words name the thing that is asked for. What follows says of what.
_END_OF_HEAD = ignoring_case(
    r"\b(?:do|does|did|is|are|was|were|has|have|had|can|could|will|would|should|must|may|of|for|on|in|at|to|from|that|before|after|when|if|per|by|with)\b"
)
_BE = ignoring_case(r"^\W*(?:is|are|was|were|do|does|did|has|have|had|can|must|should|will)\b(?: (?:the|a|an))?")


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


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCES.split(text) if s]


def _content(query: str) -> set[str]:
    """Words that say what happened or what is asked, without names and numbers."""
    names = {w for m in _CAPITAL.findall(query)[_starts_with_capital(query) :] for w in words(m)}
    return {w for w in unique_words(query) if w not in names and not w.isdigit() and w not in _EMPTY}


_EMPTY = frozenset(words(
    "much many long often name names reason reasons cause caused exactly total amount number people person still since get gets give list tell show"
))


def _starts_with_capital(query: str) -> int:
    return int(query[:1].isupper())


def _amounts_left(query: str, *, durations: bool) -> Callable[[str], bool]:
    """Whether a sentence has a number that can be an answer: no date, no version, and none that the question itself gives."""
    drop = (_DATE, _CLOCK, _NUMBERED, *(() if durations else (_DURATION,)))
    own = {n.strip(".,") for n in regex.findall(r"\d[\d.,]*", _without((_DATE, _NUMBERED), query))}
    given = ignoring_case(rf"(?<![\d.,])(?:{'|'.join(map(regex.escape, sorted(own)))})(?![\d]|[.,]\d)") if own else None

    def left(sentence: str) -> bool:
        rest = _without(drop, sentence)
        return _AMOUNT.search(given.sub(" ", rest) if given else rest) is not None

    return left


def _stated_with(value: Test, wanted: set[str] | frozenset[str]) -> Test:
    """One sentence has the value and one of these words. Without such words the value alone counts."""
    return lambda text: any(value(s) and (not wanted or not wanted.isdisjoint(words(s)) or (wanted is _CAPS and _UP_TO.search(s))) for s in _sentences(text))


def _cause(query: str) -> Test:
    about, general = _content(query), _GENERAL.search(query) is not None

    def met(text: str) -> bool:
        ss = _sentences(text)
        # A reason often stands in the sentence after the event, so the neighbours count too.
        return not any(_UNKNOWN.search(s) for s in ss) and any(
            (_CAUSE.search(s) or (general and _CONDITION.search(s))) and (not about or not about.isdisjoint(words(" ".join(ss[max(0, n - 2) : n + 2]))))
            for n, s in enumerate(ss)
        )

    return met


def _new_name(query: str) -> Test:
    """Two capitals side by side, as in a full name, that the question does not already give."""
    given = set(words(query))
    return lambda text: any(given.isdisjoint(words(m[0])) and not _MONTH.search(m[0].split()[0]) for m in _FULL_NAME.finditer(text))


def _actor(query: str, verb: str) -> Test:
    """Who leads it, who chairs it: the text has to use that word. A question who decides or controls it can use any other."""
    asked = set(words(verb))
    return _stated_with(lambda _s: True, _content(query) if _ANY_ROLE.search(verb) or not asked else asked)


def _same_month(asked: set[str]) -> Test:
    """A text that only speaks of other months is about another time. One without any month can still be the answer."""
    def met(text: str) -> bool:
        said = {m.lower() for m in _MONTH_NAME.findall(text)}
        return not said or not asked.isdisjoint(said)

    return met


def _property(query: str) -> tuple[frozenset[str], bool] | None:
    """The property that is asked for, with its other names, and whether its value is an amount."""
    m = _ASKED_PROPERTY.search(query)
    head = "" if m is None else _END_OF_HEAD.split(_BE.sub("", m[1]))[0]
    asked = words(head)
    # In "supply cap for wAMB" the last word says what it is.
    for w in reversed(asked):
        for group in _PROPERTIES:
            if w in group:
                return group, w in _MONEY
    return None


_WHY = ignoring_case(
    r"^\W*why\b|\bwhy (?:did|does|do|was|were|is|are|has|have|had|can|could|would|should|we|the)\b|\bwhat (?:caused|led to|made|triggered)\b"
    r"|\breasons?\b|\b(?:root )?cause (?:for|of|behind)\b|\broot cause\b"
)
#: "Why does it trade lower?" asks for a rule, and a rule can be told by its condition.
_GENERAL, _CONDITION = ignoring_case(r"\bwhy (?:do|does|is|are|can|should)\b"), ignoring_case(r"\b(?:when|if|unless|while)\b")
_HOW_MUCH = ignoring_case(
    r"\bhow much\b(?! (?:longer|time|notice|later|earlier))|\bwhat (?:amount|sum|share|percentage|proportion|fraction|portion)\b"
    r"|\b(?:total|exact) (?:amount|cost|loss|value|sum)\b"
)
_HOW_LONG = ignoring_case(r"\bhow (?:long|often|frequently|soon|quickly|fast)\b|\bhow much (?:longer|time|notice|later|earlier)\b")
_SPAN = ignoring_case(
    rf"{_DURATION.pattern}|\b(?:(?:\d+|{_WORD_NUMBER}|several|many) times|once|twice|daily|hourly|weekly|monthly|yearly"
    r"|annually|quarterly|continuously|immediately|instantly|at once|until|forever|permanently)\b"
)
_PERSON = (
    r"(?:person|people|individual|engineer|member|signer|guardian|auditor|developer|reviewer|researcher|founder|author|delegate|operator)s?"
)
_NAME_OF = ignoring_case(
    rf"\bnames? (?:of|and)\b|\bnamed?\b.{{0,20}}\b{_PERSON}\b|\bwho exactly\b|\bwhich {_PERSON}\b|\bwho (?:is|are|was|were) the\b"
    r"|\bwhat(?:'s| is| was) the name\b"
)
_WHO = js(r"\bwho\s+(?!(?:is|are|was|were)\b)([\p{L}]+)", "iu")
_ANY_ROLE = ignoring_case(
    r"^(?:can|could|may|must|has|have|had|does|do|did|decides?|decided|controls?|holds?|runs?|owns?|gets?|got|sets?|pays?|paid|bears?|will|should|would"
    r"|made|makes?)$"
)


def demands_of(query: str) -> list[Demand]:
    """What the answer to one part of a question has to contain."""
    out, about = [], _content(query)
    if months := {m.lower() for m in _MONTH_NAME.findall(query)}:
        out.append(Demand("month", _same_month(months)))
    if _WHY.search(query):
        out.append(Demand("cause", _cause(query)))
    if _HOW_LONG.search(query):
        out.append(Demand("duration", lambda t: _SPAN.search(t) is not None))
    elif _HOW_MUCH.search(query):
        out.append(Demand("amount", _stated_with(_amounts_left(query, durations=False), about)))
    if asked := _property(query):
        group, amount = asked
        value = _amounts_left(query, durations=True) if amount else lambda _s: True
        out.append(Demand("property", _stated_with(value, group)))
    if _NAME_OF.search(query):
        out.append(Demand("name", _new_name(query)))
    elif who := _WHO.search(query):
        out.append(Demand("actor", _actor(query, who[1])))
    return out
