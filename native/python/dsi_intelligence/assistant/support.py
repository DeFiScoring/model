"""Judges how far a claim goes beyond the lines it quotes. No check here asks a model.

    judge_support(claim, evidence) -> {verdict: "withheld", reason, questions: []}
                                    | {verdict: "needs_review", questions: [code]}
                                    | {verdict: "literal", questions: []}

"withheld": a fixed rule shows that the claim says something else, or more, than the evidence.
"literal": the claim repeats one whole statement of the evidence, or states a value that the source assigns. While
LITERAL_NEEDS_READER is on, such a claim is not settled by the rule: it needs a reader, with the question "literal_not_read".
Everything else needs a reader. A rule that finds nothing wrong is no proof that a claim is right.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import lru_cache
from itertools import zip_longest
from typing import Any

import regex

from ..core.canonical import quote as json_text
from ..core.jsre import js
from .claims import Passage, Reading, read_claim
from .dates import dates, derived_dates, mask_compared, role, same_date
from .patterns import joined, literal, made, rx, squash, trim, units
from .quantities import ADDRESS, Finding, UnreadableAmount, amounts, clock_check, number_check, order_check, version_check
from .values import normal_value, values_in

#: The one deliberate difference from the legacy rules. A list of doubtful words is never complete, and reviewers found wrong
#: claims that the literal rule accepted. So a sentence that a model repeats is not verified until somebody has read it.
LITERAL_NEEDS_READER = True

_ELLIPSIS = rx(r"…|\.{2,3}")


def _reason(code: str) -> Finding:
    return {"reason": code}


def _question(code: str) -> Finding:
    return {"question": code}


_SENTENCE = rx(r"(?<=[.!?;])\s+|\n\s*\n|\n(?=\s*[-*#|])")


def _statement_of(quote: str, passages: Iterable[str]) -> str:
    """The whole sentence or line that holds the quote. What it says besides the quote belongs to the quote."""
    for text in passages:
        for part in _SENTENCE.split(text):
            if quote in (whole := squash(part)):
                return whole
    return quote


_DEAD = rx(r"^\s*(?://|#|--)\s*(?:const |let |var |export |set )*([\w$.]+)\s*[:=]\s*(\S+)")
_COMMENTED = rx(r"^\s*(?://|#|--)")
_TAIL = rx(r"[;,]$")


def _dead_code(quote: str, passages: Sequence[str]) -> Finding | None:
    """A line that was commented out gives a value that the code no longer uses."""
    lines = [line for text in passages for line in text.split("\n")]
    for line in lines:
        off = _DEAD.search(line)
        if not off or quote not in squash(line):
            continue
        now = {v for live in lines if off[1] in live and not _COMMENTED.search(live) for v, _ in values_in(live, off[1])}
        if now and normal_value(_TAIL.sub("", off[2])) not in now:
            return _reason("source_shows_another_value")
    return None


# --- chain, address, version ----------------------------------------------------------------------------------------------

_CHAINS = (
    ("ethereum", rx(
        r"\bethereum\b|(?<!\b(?:base|op|optimism|arbitrum|polygon|avalanche|scroll|linea|zksync|unichain|mantle|blast|gnosis|solana|one|bnb|c-chain) )"
        r"\bmainnet\b|\bchain[_ ]?(?:id)?\b\W{0,4}1\b(?![.,]?\d)", "i")),
    ("base", rx(
        r"\bBase\b(?! (?:fee|rate|url|class|case|unit|currency|asset|layer|amount|path|price)s?\b)|\bbase (?:mainnet|chain|network)\b"
        r"|[\"'`]base[\"'`]|\b8453\b")),
    ("arbitrum", rx(r"\barbitrum\b|\b42161\b", "i")),
    ("optimism", rx(r"\bOptimism\b|\bOP mainnet\b|[\"'`]optimism[\"'`]|\bchain[_ ]?id\b\W{0,4}10\b")),
    ("polygon", rx(r"\bpolygon\b|\bchain[_ ]?(?:id)?\b\W{0,4}137\b", "i")),
    ("avalanche", rx(r"\bavalanche\b|\b43114\b", "i")),
    ("bnb", rx(r"\bbnb (?:smart )?chain\b|\bbsc\b", "i")),
    ("gnosis", rx(r"\bgnosis\b", "i")),
    ("scroll", rx(r"\bScroll\b|[\"'`]scroll[\"'`]")),
    ("linea", rx(r"\blinea\b", "i")),
    ("zksync", rx(r"\bzksync\b", "i")),
    ("unichain", rx(r"\bunichain\b", "i")),
    ("mantle", rx(r"\bMantle\b")),
    ("blast", rx(r"\bBlast\b(?! radius)")),
    ("solana", rx(r"\bsolana\b", "i")),
    ("sepolia", rx(r"\bsepolia\b", "i")),
    ("holesky", rx(r"\bholesky\b", "i")),
    ("hoodi", rx(r"\bhoodi\b", "i")),
    ("fuji", rx(r"\bfuji\b", "i")),
    ("amoy", rx(r"\bamoy\b", "i")),
)
_TESTNET = rx(r"\b(?:sepolia|holesky|hoodi|goerli|fuji|amoy|testnet|test network|devnet|(?:mainnet|local) fork|rehears\w+|dry run)\b", "i")
_REHEARSAL = rx(r"\b(?:fork|test|simulat\w+)\b", "i")
_LINE_END = rx(r"[.\n]")
_NOT_HEX = r"(?![\da-f])"


@lru_cache(maxsize=256)
def _chains(s: str) -> frozenset[str]:
    return frozenset(name for name, pattern in _CHAINS if pattern.search(s))


def _address_in(address: str, cited: str) -> bool:
    """An address can be shortened in the claim, as 0x12ab…9fcd. It must then fit one address of the source."""
    parts = _ELLIPSIS.split(address.lower())
    if len(parts) < 2 or not parts[1]:
        return made(f"{parts[0]}{_NOT_HEX}", "i").search(cited) is not None
    head, tail = parts[:2]
    for m in ADDRESS.finditer(cited):
        there = _ELLIPSIS.split(m[0].lower())
        if len(there) > 1 and there[1]:
            fits = there[0].startswith(head) and there[1].endswith(tail)
        else:
            fits = len(there[0]) > len(head) + len(tail) - 2 and there[0].startswith(head) and there[0].endswith(tail)
        if fits:
            return True
    return False


def _place_check(claim: str, quote: str, cited: str, statement: str) -> Finding | None:
    addresses, said, in_text = [m[0] for m in ADDRESS.finditer(claim)], _chains(claim), _chains(cited)
    if not all(_address_in(a, cited) for a in addresses):
        return _reason("address_not_in_evidence")
    if len(said) == 1 and len(in_text) > 1 and any(_beside_other_chain(a, cited, said) for a in addresses):
        return _reason("other_chain")
    # "Base Sepolia" is a testnet. A claim about it must not turn into one about the main chain.
    if _TESTNET.search(quote) and not _TESTNET.search(claim) and not _REHEARSAL.search(claim):
        return _reason("testnet_left_out")
    in_quote = _chains(statement)
    for name in (n for n, _ in _CHAINS if n in said):
        if name not in in_quote if in_quote else in_text and name not in in_text:
            return _reason("other_chain")
        if name not in in_text:
            return _reason("chain_not_in_evidence")
    if said and not in_quote:
        return _question("chain_not_in_quote")
    return _question("chain_left_out") if not said and in_text else None


def _beside_other_chain(address: str, cited: str, said: frozenset[str]) -> bool:
    """In a table of networks the address belongs to the last network that was named before it."""
    at = cited.lower().find(address.lower())
    before = cited[max(0, at - 200) : at] if at >= 0 else ""
    named = [(m.start(), name) for name, pattern in _CHAINS for m in pattern.finditer(before)]
    if not named or max(named, key=lambda x: x[0])[1] in said:
        return False
    return not _chains(_LINE_END.split(cited[at + len(address) :])[0])


# --- time -----------------------------------------------------------------------------------------------------------------

_PRESENT = rx(r"\b(?:is|are|charges?|holds?|returns?|uses?|has|have|fetch(?:es)?|calls?|reads?|gets?|runs?|pays?|earns?)\b", "i")
_WAS = rx(r"\b(?:was|were|had|stayed)\b", "i")
_START = rx(r"\b(?:since|from|after|starting|as of|beginning)(?: on| in)?\s*$")
_END = rx(r"\b(?:until|till|before|by|through|up to|ending|expires?|expired|ended)(?: on| in| at)?\s*$")
_PAST = rx(
    r"\b(?:deprecated|removed|superseded|retired|obsolete|no longer|formerly|previously|used to|until|expired|ended|deleted|purged|withdrawn"
    r"|replaced|legacy|sunset|decommissioned|dropped|was|were|had been|abandoned)\b", "i")
_OVER = rx(
    r"\b(?:deprecated|removed|superseded|retired|obsolete|no longer|formerly|previously|used to|expired|withdrawn|replaced|sunset|decommissioned"
    r"|abandoned)\b", "i")
_NOW = rx(r"\b(?:currently|now|today|at present|presently|nowadays|still|latest|up to date|these days|as things stand|to this day)\b", "i")
_UNTIL, _SNAPSHOT = rx(r"\b(?:until|through)\b", "i"), rx(r"\b(?:snapshot|as of)\b", "i")
_ORDER = rx(r"(\d{4}-\d\d-\d\d)\D{0,80}?\b(before|after|earlier than|later than)\b\D{0,80}?(\d{4}-\d\d-\d\d)", "i")
_SEQUENCE = rx(r"\b(?:before|after|first|then|later|earlier|prior to|followed by|precedes?|follows?)\b", "i")


def _spans(cited: str) -> list[int]:
    """Whole numbers of days and weeks that the source names."""
    return [
        int(q.value) * (7 if q.unit_name == "wk" else 1)
        for q in amounts(mask_compared(cited))
        if q.unit_name in ("d", "wk") and q.value.denominator == 1 and q.value < 4000
    ]


def _date_check(claim: str, cited: str) -> Finding | None:
    said = dates(claim)
    known = dates(cited) if said else []
    for d in said:
        same = [k for k in known if same_date(k.key, d.key)]
        if not same:
            derived = any(same_date(k, d.key) for k in derived_dates(cited, _spans(cited)))
            return _question("value_was_calculated") if derived else _reason("date_not_in_evidence")
        for own, other in ((_START, _END), (_END, _START)):
            if own.search(d.before) and all(other.search(k.before) for k in same):
                return _reason("time_direction_differs")
        mine = role(d)
        if mine and all((r := role(k)) and r != mine for k in same):
            return _reason("date_has_another_role")
    return None


def _time_check(claim: str, quote: str, cited: str, statement: str) -> Finding | None:
    if found := _date_check(claim, cited):
        return found
    past, now = _PAST.search(claim), _NOW.search(claim)
    if _OVER.search(quote) and not past:
        return _reason("past_state_shown_as_present")
    # "The fee was 0.30% through March" and "| /v1 | removed |" both say that this is over.
    ended = (_WAS.search(statement) and _UNTIL.search(statement)) or (statement.startswith("|") and _OVER.search(statement))
    if not past and _PRESENT.search(claim) and ended:
        return _reason("past_state_shown_as_present")
    if now and not _NOW.search(statement) and _SNAPSHOT.search(statement) and dates(statement):
        return _reason("past_state_shown_as_present")
    if order := _ORDER.search(claim):
        first, word, second = order.groups()
        earlier = word.lower() in ("before", "earlier than")
        if first >= second if earlier else first <= second:
            return _reason("order_of_dates_is_wrong")
    if now and not _NOW.search(quote):
        return _question("present_state_not_shown")
    return _question("order_needs_a_reader") if _SEQUENCE.search(claim) else None


# --- strength of the statement --------------------------------------------------------------------------------------------

_CAUSE = rx(
    r"\b(?:because|causes?|caused|causing|caus(?:al|ation)|leads? to|led to|leading to|due to|owing to|results? in|resulted in|resulting in"
    r"|as a result|therefore|thus|hence|consequently|thanks to|drives?|drove|driven by|triggered|triggering"
    r"|makes? (?:it|them|users?|the \w+) \w+|explains?|responsible for|reason (?:for|that|why)|brought about|attributable|stems? from"
    r"|stemmed from|so that|which is why|is why|prevents?|prevented|ensures?|forces?|forced)\b", "i")
_ABSOLUTE = rx(
    r"\b(?:safe|safely|safety|secure|secured|security is|bug-free|flawless|guarantee[sd]?|guaranteed|proven|proves|risk-free|no risk|trustless"
    r"|unhackable|battle-tested|bulletproof|sound|solid|robust|immune|invulnerable|free (?:of|from)"
    r"|cannot be (?:hacked|exploited|drained|attacked|lost|stolen)"
    r"|no (?:known |open |remaining |outstanding |critical |security )*(?:vulnerabilit(?:y|ies)|bugs?|issues?|flaws?|weakness(?:es)?|findings?"
    r"|problems?|exploits?)|(?:fully|completely|entirely|thoroughly) \w+|clean bill|nothing to worry|certif(?:y|ies|ied)|endorse[sd]?|vouch\w*"
    r"|signed off|all (?:of )?(?:the )?(?:contracts?|code|findings|issues))\b", "i")
_AUDIT = rx(r"\baudit\w*|\bformal(?:ly)? verif\w*|\bpen(?:etration)?[- ]?test\w*|\bsecurity review\w*|\breviewers?\b|\bauditors?\b", "i")
_AI = rx(
    r"\b(?:the (?:local |small |compact |language )?(?:model|assistant|network)|llms?|(?:language|embedding|local|quantized|\d+b) models?"
    r"|qwen[\w.-]*|deepseek[\w.-]*|gemma[\w.-]*|devstral[\w.-]*|mistral[\w.-]*|llama[\w.-]*|gpt[\w.-]*|claude[\w.-]*|checkpoint)\b", "i")
_ABILITY = rx(
    r"\b(?:can|could|able|capab\w*|supports?|supported|understands?|reasons?|knows?|solves?|outperforms?|beats?|better|best|accura\w*|reliab\w*"
    r"|qualified|approved|correct\w*|perfect\w*|human|expert\w*|detects?|identif\w*|predicts?|writes?|speaks?|fluent\w*|handles?|remembers?"
    r"|learns?|trained|matches|surpass\w*|suitable|ready|competent|proficient|excels?|masters?|never|always)\b", "i")
_UNABLE = rx(r"\b(?:cannot|can't|can not|not able|unable)\b", "i")
_HEDGE = rx(
    r"\b(?:may|might|could|possibly|perhaps|likely|probably|appears?|seems?|suggests?|planned|plans?|proposed?|proposal|expected|intends?"
    r"|intended|todo|draft|estimated?|assum(?:e|es|ed|ption|ing)|hypothes\w+|would|roughly|approximately|about|around|if|unless|when|except"
    r"|provided|only|partial(?:ly)?|some|most|many|few|several|sample|subset|excluding|limited|out of scope|not covered)\b", "i")
_NEG = rx(r"\b(?:not|never|no|none|nor|neither|without|cannot|\w+n't|isn’t|doesn’t)\b", "i")
_NEG_LIKE = rx(
    r"\b(?:nobody|nothing|not|never|no|none|nor|neither|without|cannot|\w+n't|false|null|undefined|only|fails?|failed|refuses?|refused|rejects?"
    r"|rejected|den(?:y|ies|ied)|disabled?|missing|absent|lacks?|empty|unknown|unavailable|excludes?|excluded|forbids?|forbidden|omits?|skips?"
    r"|skipped|ignores?|ignored|blocks|blocked|un\w{4,}|in(?:valid|complete|eligible)|zero|out(?:side)? (?:of )?(?:the |their |its )?scope"
    r"|except|pending|awaiting|yet to|outside)\b", "i")
_EVERY = rx(r"\b(?:all|every|always|any|each|entire|whole|everything|everyone|anyone|in every case|universally|across the board)\b", "i")
_DISAGREE = rx(
    r"\b(?:disagree\w*|conflict\w*|contradict\w*|differ\w*|whereas|while|but|however|although|dispute[sd]?|contested|inconsistent|mixed"
    r"|unresolved|not agree|on the other hand|versus)\b", "i")
_FACT_OF_RUN = rx(
    r"\b(?:in use|in service|operational|online|activated?|available to (?:users|customers|everyone)|goes? out|receiv(?:es|ing) traffic"
    r"|serv(?:es|ing) (?:users|customers|traffic|requests)|rolled out|users (?:can|see|get|are)|customers (?:can|see|get|are)|running in"
    r"|runs in production|production (?:already |now )?(?:uses|runs|has)|has been released|is released|went out|turned on|switched on)\b", "i")
# "The analysis does not show that it caused the rise" denies a cause.
_DENIED = rx(r"\b(?:not|no|cannot|never|unclear|\w+n't)\b[^.;,]{0,60}$", "i")
# A "Safe" inside a sentence is the name of a wallet.
_WALLET = rx(r"(?<=[a-z,] )Safe\b")


def _words(pattern: regex.Pattern[str], s: str) -> set[str]:
    return {m[0].lower() for m in pattern.finditer(s)}


def _overstated(claim: str, quote: str, cited: str) -> bool:
    """More assurance than the quote gives. "No critical findings" can stand in the passage outside the quote."""
    words = _words(_ABSOLUTE, _WALLET.sub("wallet", claim))
    in_quote = quote.lower()
    return any(w not in in_quote and not (w.startswith("no ") and w in cited.lower()) for w in words)


def _too_strong(claim: str, quote: str, cited: str, contested: bool) -> str | None:
    if not _CAUSE.search(quote) and any(not _DENIED.search(claim[: m.start()]) for m in _CAUSE.finditer(claim)):
        return "cause_not_in_evidence"
    if _overstated(claim, quote, cited) or (_AUDIT.search(claim) and not _AUDIT.search(quote)):
        return "assurance_overstated"
    # Saying that a model cannot do something claims no ability, when the source says so too.
    if _AI.search(claim) and not (_UNABLE.search(claim) and _NEG.search(quote)) and not _words(_ABILITY, claim) <= _words(_ABILITY, quote):
        return "model_ability_not_in_evidence"
    if _FACT_OF_RUN.search(claim) and not _FACT_OF_RUN.search(quote):
        return "live_state_not_shown_by_source"
    if contested and not _DISAGREE.search(claim):
        return "disagreement_not_stated"
    # The quote says that something is not so, and the claim drops the "not".
    return "negation_left_out" if _NEG.search(quote) and not _NEG_LIKE.search(claim) else None


def _open_questions(claim: str, quote: str) -> Iterator[str]:
    if not _words(_HEDGE, quote) <= _words(_HEDGE, claim):
        yield "condition_or_doubt_left_out"
    if _NEG.search(claim) and not _NEG_LIKE.search(quote):
        yield "negation_not_in_quote"
    if _EVERY.search(claim) and not _EVERY.search(quote):
        yield "general_statement_from_one_case"
    if _AUDIT.search(claim):
        yield "scope_of_the_review"
    if _CAUSE.search(claim):
        yield "cause_needs_a_reader"


# --- literal support ------------------------------------------------------------------------------------------------------
# This accepts a few exact forms and nothing else. Everything unclear goes to a reader.

_CODE_SPAN, _BOLD = rx(r"`([^`]*)`"), rx(r"(?<![\w*])\*\*(?=\S)([^*]+)\*\*(?![\w*])")
_FULL_STOP = rx(r"[.!]+$")


def _wording(s: str) -> str:
    """The wording as it stands. Signs, comparison marks, units and capitals stay, because each can change the meaning."""
    s = trim(_FULL_STOP.sub("", _BOLD.sub(r"\1", _CODE_SPAN.sub(r"\1", squash(s)))))
    first = 2 if "\ud800" <= s[:1] <= "\udbff" and "\udc00" <= s[1:2] <= "\udfff" else 1
    return units(joined(s[:first]).lower()) + s[first:]


_DEPENDENT = rx(r"^\s*(?:[-*+#|>]|\d+[.)]\s|//|/\*|<!--)")
_DOUBTFUL = rx(
    r"\b(?:reject\w*|wrong\w*|false\w*|untrue|incorrect\w*|mistake\w*|myths?|not|no|never|\w+n't|deprecated|obsolete|outdated|stale|superseded"
    r"|expired|old|former\w*|previous\w*|histor\w*|archiv\w*|removed|ideas?|proposals?|proposed|drafts?|todo|planned|plans?|examples?"
    r"|hypothe\w+|assum\w+|suppose|imagine|alternatives?|considered|open questions?|claims?|quotes?|tests?|testing|testnets?|staging|dev"
    r"|development|local|mocks?|fixtures?|samples?|if|unless|until|when|once|only)\b", "i")
# The next sentence can take back the one before it: "This is no longer true.", "But only on Base.", "It was changed in May."
_POINTS_BACK = rx(
    r"^\s*[\"'(]?(?:this|that|these|those|the (?:above|previous|last|former)|but|however|though|although|except|unless|until|only|or|not"
    r"|no longer|if)\b", "i")
_PRONOUN = rx(r"^\s*(?:it|they)\b", "i")
_CHANGED = rx(r"\b(?:was|were|had|used|ended|changed|stopped)\b", "i")
_PARAGRAPH = rx(r"\n\s*\n")
_PART = rx(r"(?<=[.!?;:])\s+|\n(?=\s*(?:[-*+#|>]|\d+[.)]\s|//))")
_HEADING = rx(r"^\s*#{1,6}\s")
_WHOLE_END, _LEAD_END = rx(r"[.!][\"')*`]*\s*$"), rx(r"[:?][\"')]*\s*$")
_LOWER_START = js(r"^\s*\p{Ll}")
_GAP = rx(r"\s+")


def _takes_back(following: str) -> bool:
    return _POINTS_BACK.search(following) is not None or (
        _PRONOUN.search(following) is not None and (_DOUBTFUL.search(following) or _CHANGED.search(following)) is not None
    )


def _short(s: str) -> bool:
    return len(_GAP.split(trim(s))) < 3


def _statements(text: str) -> list[str]:
    """Whole sentences that stand on their own.

    Nothing before or after them, and no heading above them, could turn the meaning around. After a question, a lead-in
    with a colon, a fragment or a doubtful sentence, the rest of the paragraph does not count.
    """
    out, heading, lead, first = [], False, False, True
    for paragraph in _PARAGRAPH.split(text):
        parts = [p for p in _PART.split(paragraph) if trim(p)]
        doubt = lead
        for part, following in zip_longest(parts, parts[1:], fillvalue=""):
            if _HEADING.search(part):
                heading, doubt, lead, first = _DOUBTFUL.search(part) is not None, False, False, False
                continue
            # A passage can begin or end in the middle of a sentence.
            whole = _WHOLE_END.search(part) and not (first and _LOWER_START.search(joined(part)))
            limited = following and (_short(following) or _takes_back(following))
            if whole and not _DEPENDENT.search(part) and not heading and not doubt and not limited:
                out.append(_wording(part))
            lead = _LEAD_END.search(part) is not None
            doubt = doubt or lead or _short(part) or (len(part) < 80 and _DOUBTFUL.search(part) is not None)
            first = False
    return out


_COMMENT = rx(r"/\*[\s\S]*?\*/|<!--[\s\S]*?-->|(?:^|\s)(?://|#|--)[^\n]*")
_BLOCK_COMMENT = rx(r"/\*[\s\S]*?\*/|<!--[\s\S]*?-->")
_COMMENT_LINE = rx(r"^\s*(?://|--|\*|#(?!#*\s+\S.*$)|#\s*[\w$.]+\s*[:=])")
_LINE_COMMENT = rx(r"(^|\s)//.*$")


def _doubtful_comment(text: str, name: str) -> bool:
    """Comments say what a value is for. One that casts doubt or that speaks about this name sends the value to a reader."""
    about = made(rf"(?<![\w$]){literal(name)}(?![\w$])", "i")
    return any(_DOUBTFUL.search(m[0]) or about.search(m[0]) for m in _COMMENT.finditer(text))


def _uncommented(text: str) -> str:
    """The source without its comments. A value that stands only in a comment is not set."""
    lines = _BLOCK_COMMENT.sub(" ", text).split("\n")
    return "\n".join(_LINE_COMMENT.sub(lambda m: m[1], line) for line in lines if not _COMMENT_LINE.search(line))


_CONTROL = rx(r"\b(?:if|else|elif|switch|case|for|while|do|catch|except|try|finally|when|function|def)\b|=>|\?")
_INDENT, _JOINER = rx(r"^\s*"), rx(r"[_-]")
_STEP, _CONST = rx(r"=[^=].*;\s*$"), rx(r"\bconst\b")
_SECTION, _LEAD_IN, _CLOSED = rx(r"^\s*(?:#{1,6}\s|\[)"), rx(r":\s*$"), rx(r"[;}]\s*$")


def _indent(line: str) -> int:
    return len(_INDENT.search(line)[0])  # type: ignore[index]


def _doubtful_name(line: str) -> bool:
    return _DOUBTFUL.search(_JOINER.sub(" ", line)) is not None


def _sets_plainly(text: str, name: str) -> bool:
    """One line does nothing but set the name, nothing else in the passage changes it, and no block or heading around it limits it."""
    n = literal(name)
    changed = made(
        rf"(?<![\w$.]){n}\s*(?:\+\+|--|(?:[-+*/%&|^]|\*\*|<<|>>>?|&&|\|\||\?\?)=)|(?:\+\+|--)\s*{n}(?![\w$])|\b(?:let|var)\s+{n}(?![\w$])")
    if text.count("`") % 2 or changed.search(text):
        return False
    plain = made(rf"^\s*(?:export\s+)?(?:const\s+)?([\"']?){n}\1\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|-?[\w.]+(?:\s*\*\s*[\w.]+)*)\s*[,;]?\s*$")
    lines = text.split("\n")
    at = [i for i, line in enumerate(lines) if name in line and plain.search(line)]
    if len(at) != 1:
        return False
    i = at[0]
    # `name = 5;` without const is a step of a program, and a later step can change it.
    if _STEP.search(lines[i]) and not _CONST.search(lines[i]):
        return False
    # A template string that opened above and is still open holds text, not settings.
    if sum(line.count("`") for line in lines[:i]) % 2:
        return False
    return _nothing_limits(lines[:i], _indent(lines[i]))


def _nothing_limits(above: Sequence[str], depth: int) -> bool:
    near = True
    for distance, line in enumerate(reversed(above), 1):
        if not trim(line):
            near = False
            continue
        if _indent(line) < depth:
            depth = _indent(line)
            if _CONTROL.search(line) or _doubtful_name(line):
                return False
        # A heading, a [section] or a lead-in of the same block.
        if _SECTION.search(line):
            return not _doubtful_name(line)
        if _LEAD_IN.search(line) and (near or distance == 2) and _DOUBTFUL.search(line):
            return False
        if distance == 1 and _CONTROL.search(line) and not _CLOSED.search(line):
            return False
    # An indented line whose block starts above the passage: nobody can see what limits it.
    return depth == 0


# "`name` is value", with nothing else in the sentence.
_VALUE_ONLY = rx(
    r"^(?:the (?:value|field|constant|flag|setting|column) )?`?([\w$.]+)`?(?: (?:field|flag|value|constant))? (?:is|equals|has the value|is set to) "
    r"(`[^`]+`|\"[^\"]*\"|-?[\d_,.]*\d|true|false|null)\.?$", "i")
_TICKS = rx(r"^`|`$")


def _literal_support(claim: str, cited: Sequence[str]) -> bool:
    # Whether something is safe is a judgement. A source that says so is not enough.
    if _ABSOLUTE.search(claim) or _AUDIT.search(claim):
        return False
    own = _wording(claim)
    if own.count(" ") >= 2 and any(own in _statements(t) for t in cited):
        return True
    m = _VALUE_ONLY.search(claim)
    if not m:
        return False
    name, raw = m[1], _TICKS.sub("", m[2])
    want, code = normal_value(raw) or json_text(raw), [_uncommented(t) for t in cited]
    if {v for t in code for v, _ in values_in(t, name)} != {want}:
        return False
    return not any(name in t and _doubtful_comment(t, name) for t in cited) and all(name not in t or _sets_plainly(t, name) for t in code)


# --- signs and new words --------------------------------------------------------------------------------------------------

_SIGNED = rx(r"(?<![\w.,])\d+(?:[.,]\d+)*")
_MARK = rx("(?:(?<!\\w)[-+\u2212]|(?:[~\u2248\u2264\u2265]|(?<!=)[<>]=?)\\s?)$")
_NUMBER = rx(r"\d+(?:[.,]\d+)*")
_LONG_WORD = js(r"\p{L}{4,}")


def _signed(s: str) -> list[tuple[str, str]]:
    """Numbers with the sign, comparison or "about" mark in front of them."""
    out = []
    for m in _SIGNED.finditer(s):
        # No mark looks back further than three characters.
        found = _MARK.search(s[max(0, m.start() - 4) : m.start()])
        mark = trim(found[0]) if found else ""
        out.append((m[0].replace(",", ""), "-" if mark == "\u2212" else mark))
    return out


def _signs_differ(claim: str, cited: str) -> bool:
    """A number of the claim that the source has only with another mark."""
    there: dict[str, set[str]] = {}
    for n, mark in _signed(cited):
        there.setdefault(n, set()).add(mark)
    return any(n in there and mark not in there[n] for n, mark in _signed(claim))


def _new_words(claim: str, cited: str) -> bool:
    """Most of the longer words of the claim do not occur in the cited passages, not even by their first letters."""
    low, long = units(joined(cited).lower()), {units(m[0]) for m in _LONG_WORD.finditer(joined(claim).lower())}
    return bool(long) and sum(w[:5] not in low for w in long) * 2 > len(long)


def _digits(s: str) -> set[str]:
    return {m[0].replace(",", "") for m in _NUMBER.finditer(s)}


# --- the verdict ----------------------------------------------------------------------------------------------------------


def _withheld(reason: str) -> dict[str, Any]:
    return {"verdict": "withheld", "reason": reason, "questions": []}


def _findings(c: Reading, contested: bool) -> Iterator[Finding]:
    """Every rule in order. The first reason ends the work."""
    statement = _statement_of(c.quote, c.passages)
    checks = (
        lambda: _dead_code(c.quote, c.passages),
        lambda: _place_check(c.text, c.quote, c.body, statement),
        lambda: version_check(c.text, statement, c.body),
        lambda: _time_check(c.text, c.quote, c.body, statement),
        lambda: clock_check(c.text, c.body),
        lambda: order_check(mask_compared(c.text)),
    )
    for check in checks:
        yield check() or {}
    reason, questions = c.numbers if c.text == c.raw else number_check(c.text, c.source)
    reason = reason or _too_strong(c.text, c.quote, c.body, contested)
    if reason:
        yield _reason(reason)
    for q in (*questions, *_open_questions(c.text, c.quote)):
        yield _question(q)


def judge_support(claim: Mapping[str, Any], evidence: Mapping[str, Passage], *, literal_needs_reader: bool | None = None) -> dict[str, Any]:
    """literal_needs_reader: None takes LITERAL_NEEDS_READER. False gives the legacy result, for comparisons only."""
    problem, c = read_claim(claim, evidence)
    if c is None:
        return _withheld(problem or "unknown_evidence")
    cited = [evidence[label] for label in claim["evidence"]]
    # The passages that hold the quote decide. Another cited passage can add words, but it is not what was quoted.
    contested, unchecked = any(e.contested for e in cited), any(e.unchecked for e in cited)
    if not contested and not unchecked and _literal_support(c.text, c.passages):
        if LITERAL_NEEDS_READER if literal_needs_reader is None else literal_needs_reader:
            return {"verdict": "needs_review", "questions": ["literal_not_read"]}
        return {"verdict": "literal", "questions": []}
    questions = {"does_the_claim_follow"}
    try:
        for found in _findings(c, contested):
            if "reason" in found:
                return _withheld(found["reason"])
            questions |= set(found.values())
    except UnreadableAmount:
        return _withheld("unsupported_number")
    if not _digits(c.text) <= _digits(c.quote):
        questions.add("number_not_in_quote")
    if _signs_differ(c.text, c.body):
        questions.add("sign_or_bound_differs")
    if _new_words(c.text, c.body):
        questions.add("words_not_in_source")
    if unchecked:
        questions.add("approval_not_checked")
    if contested:
        questions.add("sources_disagree")
    return {"verdict": "needs_review", "questions": sorted(questions)}
