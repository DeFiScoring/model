"""What a question asks for, read from its form alone: its parts, the names it uses and the kind of answer it needs.

Every rule here can only make the retriever abstain or search more narrowly. None of them can support an answer.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import regex

from ..core.jsre import js
from ..core.kit import trim
from .text import ignoring_case, units

Name = list[str]
Fits = Callable[[str], bool]

_WH = "who|whom|whose|what|which|when|where|why|how|is|are|was|were|does|do|did|can|could|should|has|have|will|list|show|explain|describe|find"
_JOINT = js(rf"(?:\?|;)\s+(?=\p{{L}})|,?\s+(?:and|but)\s+(?:also\s+)?(?=(?:{_WH})\b)", "iu")
_LONGER_WORD, _WORD = js(r"[\p{L}\p{N}]{3,}", "u"), js(r"[\p{L}\p{N}_$]+", "u")
_MAX_PARTS = 4


def parts_of_question(query: str) -> list[str]:
    """Splits "What does X charge, and who can change Y?" into its questions.

    Only a joint that is followed by a question word counts, so "bridges and oracles" stays together. A part without two
    words of its own stays with the one before.
    """
    out: list[str] = []
    for p in filter(None, map(trim, _JOINT.split(query))):
        if out and len(_LONGER_WORD.findall(p)) < 3:
            out[-1] += f" and {p}"
        else:
            out.append(p)
    return out if 1 < len(out) <= _MAX_PARTS else [query]


def with_subject(parts: list[str]) -> list[dict[str, Any]]:
    """One part often leaves the subject out: "Why did X stop, and how much was lost?". It gets the names of the part before.

    The first part has none before it, so it gets those of the next part that has any.
    """
    named = [names_in(p) for p in parts]
    last = next(filter(None, named), [])
    out = []
    for text, own in zip(parts, named, strict=True):
        last = own or last
        # The borrowed names are searched for and required. They are no words that a passage covers, because then a passage
        # about the name alone would seem to answer.
        search = text if own or not last else f"{text} {' '.join(' '.join(n) for n in last)}"
        out.append({"text": text, "names": last, "search": search})
    return out


_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_PLAIN = js(f"^(?:I|A|{_WH}|{_MONTHS})$", "iu")
_QUOTED, _SENTENCE = js(r'["`][^"`]*["`]'), js(r"[.?!;]\s+")
_LONG, _SHORT_NUMBER, _CAPITAL = js(r"^\p{L}{3,}$", "u"), js(r"^\d{1,3}$"), js(r"^\p{Lu}[\p{L}]+$", "u")
_VERSION = ignoring_case(r"^v\d+$")
_BEFORE_NUMBER = ignoring_case(r"^(?:in|on|at|to|by|for|than|over|under|about|the|top|last|first|next|of|day|block)$")


def names_in(query: str) -> list[Name]:
    """Names that an answer has to be about, as word lists in lower case.

    A word with a capital inside the sentence, a word with a digit such as "V3", and a numbered thing such as "audit 2".
    """
    names: dict[str, Name] = {}

    def add(*ws: str) -> None:
        k = [w.lower() for w in ws]
        names[" ".join(k)] = k

    for sentence in _SENTENCE.split(_QUOTED.sub(" ", query)):
        ws = _WORD.findall(sentence)
        for i, w in enumerate(ws):
            after = ws[i + 1] if i + 1 < len(ws) else ""
            if _SHORT_NUMBER.search(after) and _LONG.search(w) and not _PLAIN.search(w) and not _BEFORE_NUMBER.search(w):
                add(w, after)
            elif _VERSION.search(w) or (i > 0 and _CAPITAL.search(w) and not _PLAIN.search(w)):
                add(w)
    return list(names.values())


_COUNT = (
    r"\d[\d.,]*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty(?:-\w+)?"
    r"|half|no|zero|none|hundred|thousand|million"
)
_HAS_NUMBER, _IS_COUNT = ignoring_case(rf"\d|\b(?:{_COUNT}|twice|once)\b"), ignoring_case(f"^(?:{_COUNT})$")
_HAS_DATE = ignoring_case(rf"\b(?:{_MONTHS})\b|\b\d{{4}}\b|\b(?:day|week|month|year)s?\b|\b(?:after|before|until|once|when)\b")
_ORDINALS = ("second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
#: Someone who can act: a role, or "by" with a name.
_HAS_ACTOR = js(
    r"\b(?:teams?|firms?|compan(?:y|ies)|councils?|daos?|committees?|multisigs?|guardians?|holders?|owners?|operators?|authors?|developers?|engineers?"
    r"|reviewers?|auditors?|admin\w*|governance|members?|voters?|keepers?|validators?|reporters?|signers?|treasury|people|person|anyone|everyone|nobody)\b"
    r"|\bby (?:the )?\p{Lu}", "iu",
)
_BY_NAME = js(r"\bby \p{Lu}", "u")
_SENTENCES, _SPACES, _NOUN_ENDING = js(r"(?<=[.!?])\s+"), js(r"\s+"), js(r"(?:ies|es|s|y)$")
_COUNTED_WORD = js(r"[\p{L}\p{N}.,]*[\p{L}\p{N}]", "u")


def _has(pattern: regex.Pattern[str]) -> Fits:
    return lambda text: pattern.search(text) is not None


def _root(w: str) -> str:
    return _NOUN_ENDING.sub("", w.lower())


def _counts(phrase: str) -> Fits:
    """ "how many borrowers": the count has to stand next to one of these words, in one sentence."""
    nouns = {_root(w) for w in _SPACES.split(phrase) if len(units(w)) > 2}

    def test(text: str) -> bool:
        for s in _SENTENCES.split(text):
            ws = _COUNTED_WORD.findall(s)
            for i, w in enumerate(ws):
                if _root(w) in nouns and any(_IS_COUNT.search(x) for x in [*ws[max(0, i - 5) : i], *ws[i + 1 : i + 4]]):
                    return True
        return False

    return test


def _role(m: regex.Match[str]) -> Fits:
    """The answer is a name. The passage has to use the word that was asked for, or say by whom."""
    named = ignoring_case(rf"\b{m[1]}s?\b")
    return lambda text: named.search(text) is not None or _BY_NAME.search(text) is not None


def _same_ordinal(m: regex.Match[str]) -> Fits:
    return _has(ignoring_case(rf"\b(?:{m[1]}|{_ORDINALS.index(m[1].lower()) + 2})\b"))


_ASKS: tuple[tuple[regex.Pattern[str], Callable[[regex.Match[str]], Fits]], ...] = (
    (
        ignoring_case(r"\bhow (?:much|long|old|often|large|big|high|fast)\b|\bwhat (?:share|percentage|proportion|number|fraction)\b"),
        lambda _m: _has(_HAS_NUMBER),
    ),
    (
        js(
            r"\bhow many ((?:(?!(?:did|do|does|is|are|was|were|has|have|had|can|could|must|should|will|of|in|on|at|before|after|per|to)\b)"
            r"[\p{L}\p{N}-]+ ?){1,4})", "iu",
        ),
        lambda m: _counts(m[1]),
    ),
    (ignoring_case(r"^\W*(?:when|(?:on |by |since )?what (?:date|day))\b(?! .{0,40}\b(?:it|they)\b)"), lambda _m: _has(_HAS_DATE)),
    (ignoring_case(r"^\W*(?:who|whom|whose)\b"), lambda _m: _has(_HAS_ACTOR)),
    (ignoring_case(r"\bwhich (firm|company|team|person|auditor|engineer|developer|reviewer|exchange|provider|bank|custodian)\b"), _role),
    # "first" is often an adverb, so it is not on the list.
    (ignoring_case(rf"\b({'|'.join(_ORDINALS)})\b"), _same_ordinal),
)


def answer_form(query: str) -> Fits | None:
    """A test that a passage must pass to answer the question, or None. A passage without a number cannot say how many."""
    # Only the pattern for dates counts characters, and it counts UTF-16 units. The others give the same for both forms.
    counted = units(query)
    tests = [make(m) for pattern, make in _ASKS if (m := pattern.search(query if pattern is _ASKS[1][0] else counted))]
    return (lambda text: all(t(text) for t in tests)) if tests else None
