"""Reads amounts, clock times and versions out of a text and compares them exactly. No floating point decides here.

A number of a claim can be the number of the evidence, a correct conversion of it, a rounding, or the result of one
step of arithmetic on numbers that the quote shows. Everything after the first is a question for the reader, because
the fixed rules see that the number can be right and not that it is about the same thing. A number that has none of
these origins is withheld.

All functions take text in the units() form of patterns.py. A check returns None, {"reason": ...} or {"question": ...}.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise

import regex

from ..core.jsre import js
from .patterns import fold, joined, made, rx, stands_alone, trim, units

Finding = dict[str, str]


class UnreadableAmount(ValueError):
    """An amount with a letter that only looks like one of ours. The claim is withheld."""


_DECIMAL = rx(r"^(\d+)(?:\.(\d+))?(?:e([+-]?\d{1,3}))?$", "i")


def _decimal(s: str) -> Fraction | None:
    """ "1,300.50", "86_400", "1.5e18". None for a size that no source here means."""
    m = _DECIMAL.search(s.replace(",", "").replace("_", ""))
    if not m:
        return None
    whole, frac, exponent = m[1], m[2] or "", int(m[3] or 0)
    if len(whole) > 90 or len(frac) > 40 or abs(exponent) > 90:
        return None
    v = Fraction(int(whole + frac), 10 ** len(frac))
    return v / 10**-exponent if exponent < 0 else v * 10**exponent


@dataclass(frozen=True, slots=True)
class Unit:
    name: str
    dim: str
    sizes: tuple[int, ...]  # in the base unit of the dimension. With two sizes the word is used for both


_WEI, _GWEI, _ETH = 1, 10**9, 10**18
_SECOND = 1_000_000
_UNITS = [
    (words, Unit(name, dim, sizes))
    for name, words, dim, sizes in (
        ("ms", "milliseconds?|millis|msecs?|ms", "time", (1000,)),
        ("us", "microseconds?|µs|us", "time", (1,)),
        ("s", "seconds?|secs?|s", "time", (_SECOND,)),
        ("min", "minutes?|mins?", "time", (60 * _SECOND,)),
        ("h", "hours?|hrs?|h", "time", (3600 * _SECOND,)),
        ("d", "days?", "time", (86400 * _SECOND,)),
        ("wk", "weeks?", "time", (604800 * _SECOND,)),
        ("mo", "months?", "month", (1,)),
        ("quarter", "quarters?", "month", (3,)),
        ("yr", "years?", "month", (12,)),
        ("blocks", "blocks?", "blocks", (1,)),
        ("slots", "slots?", "slots", (1,)),
        ("epochs", "epochs?", "epochs", (1,)),
        ("bps", "basis points?|bps|bips?", "ratio", (1,)),
        ("pct", "percent(?:age points?)?|pct|%", "ratio", (100,)),
        ("wei", "wei", "eth", (_WEI,)),
        ("gwei", "gwei", "eth", (_GWEI,)),
        ("eth", "ether|w?eth", "eth", (_ETH,)),
        ("ray", "rays?", "ray", (1,)),
        ("wad", "wads?", "wad", (1,)),
        ("kb", "kilobytes?|kb|kib|ki", "bytes", (1000, 1024)),
        ("mb", "megabytes?|mb|mib|mi", "bytes", (1000**2, 1024**2)),
        ("gb", "gigabytes?|gb|gib|gi", "bytes", (1000**3, 1024**3)),
        ("bytes", "bytes?", "bytes", (1,)),
        ("kbit", "kbits?|kbps|kilobits?", "bits", (1000,)),
        ("mbit", "mbits?|mbps|megabits?", "bits", (1000**2,)),
        ("gbit", "gbits?|gbps|gigabits?", "bits", (1000**3,)),
        ("bits", "bits?", "bits", (1,)),
        ("tokens", "tokens?", "tokens", (1,)),
        ("shares", "shares?", "shares", (1,)),
        ("usd", "usd|dollars?|usdc|usdt", "usd", (100,)),
        ("cents", "cents?", "usd", (1,)),
        ("eur", "eur|euros?", "eur", (1,)),
    )
]
_UNIT_WORD = "|".join(words for words, _ in _UNITS)
_UNIT = [(rx(f"^(?:{words})$", "i"), unit) for words, unit in _UNITS]
# The micro sign and the Greek letter are one letter when case is ignored.
_MICRO = str.maketrans({"\u03bc": "µ", "\u039c": "µ"})


@lru_cache(maxsize=1024)
def _unit_of(word: str) -> Unit | None:
    word = word.translate(_MICRO)
    return next((unit for pattern, unit in _UNIT if pattern.search(word)), None)


_SCALE = {"thousand": 3, "k": 3, "million": 6, "mn": 6, "m": 6, "billion": 9, "bn": 9, "b": 9, "trillion": 12}
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORD = f"(?:{'|'.join(_TENS)})(?:[- ](?:{'|'.join(_ONES[1:10])}))?|{'|'.join(reversed(_ONES))}|a hundred|hundred|a dozen|dozen"
_ARTICLE = rx("^an?$", "i")


def _word_value(word: str) -> int:
    parts = [p for p in word.lower().replace("-", " ").split(" ") if p != "a"]
    if parts[0] == "hundred":
        return 100
    if parts[0] == "dozen":
        return 12
    try:
        if parts[0] not in _TENS:
            return _ONES.index(parts[0])
        return (_TENS.index(parts[0]) + 2) * 10 + (_ONES.index(parts[1]) if len(parts) > 1 else 0)
    except ValueError:
        raise UnreadableAmount from None


_DIGITS = r"\d[\d_]*(?:,\d{3}(?!\d))*(?:\.\d+)?(?:e[+-]?\d{1,3})?n?"
_AMOUNT = rx(
    rf"(?<![\w.])([$€])?(?:({_DIGITS})((?:\s*\*\s*{_DIGITS})*)|(?<![-])\b({_WORD}|an?(?= (?:single )?(?:hour|minute|second|day|week|month|year)\b))\b)"
    rf"(?:\s?(thousand|million|billion|trillion|bn|mn|[kKMB])(?![\w]))?(?:[\s-]?(?:single )?({_UNIT_WORD})(?![\w]))?",
    "i",
)
# This one pattern folds case over all of Unicode, so these letters count as s, k and the micro sign.
_FOLDED = str.maketrans({"\u017f": "s", "\ufdd0": "k", "\u212a": "k", "\u03bc": "µ", "\u039c": "µ"})
_LIST = rx(r"[[(]\d+(?:\s*,\s*\d+)+[\])]")
_NAME = rx(r"([A-Za-z_$][\w$]*)[\"'`]?\s*(?:[:=]|=>|is|of|equals|(?:is )?set to|defaults to)\s*$")
_HUMP = rx(r"([a-z\d])([A-Z])")
_NOTE = rx(r"^[^\S\n]*[,;]?[^\S\n]*(?://|#|--|/\*)[^\S\n]*(?:in )?([A-Za-zµ%]+)")
_NOT_DIGIT = rx(r"\D")


@dataclass(eq=False, slots=True)
class Amount:
    value: Fraction
    unit: Unit | None
    name: str | None  # the name that the text gives this value to
    word: bool  # written as a word
    article: bool  # "an hour"
    scaled: bool  # "million"
    digits: int  # after the decimal point
    scale: int
    at: int
    end: int
    before: str
    after: str
    dim: str | None = field(init=False)
    bases: tuple[Fraction, ...] = field(init=False)  # the value in the base unit, once for each size

    def __post_init__(self) -> None:
        self.dim = self.unit.dim if self.unit else None
        self.bases = tuple(self.value * s for s in self.unit.sizes) if self.unit else (self.value,)

    @property
    def unit_name(self) -> str | None:
        return self.unit.name if self.unit else None


def _written_value(m: regex.Match[str], text: str) -> Fraction | None:
    if m[2] is None:
        word = text[slice(*m.span(4))]
        return Fraction(1 if _ARTICLE.search(word) else _word_value(word))
    value = Fraction(1)
    for part in [m[2], *m[3].split("*")[1:]]:
        v = _decimal(trim(part).removesuffix("n"))
        if v is None:
            return None
        value *= v
    return value


def _unit_near(name: str | None, after: str) -> Unit | None:
    # A name can carry the unit of its value: ttl_ms, delaySeconds, fee_bps.
    parts = [p for p in _HUMP.sub(r"\1_\2", name or "").split("_") if p]
    unit = _unit_of(parts[-1]) if parts and name != parts[-1] else None
    if unit is None and (note := _NOTE.search(after)):
        unit = _unit_of(note[1])
    return unit


def amounts(source: str) -> list[Amount]:
    """Every amount of a text with its unit: "300 ms", "$5", "two weeks", 24 * 60 * 60, ttl_ms = 300, "delaySeconds": 4."""
    # In [100,200] the comma separates two numbers. In 1,300 it does not.
    text = _LIST.sub(lambda m: m[0].replace(",", ";"), source)
    out = []
    for m in _AMOUNT.finditer(text if text.isascii() else text.translate(_FOLDED)):
        value = _written_value(m, text)
        if value is None:
            continue
        at, end = m.span()
        scale = 0
        if m[5] is not None:
            scale = _SCALE.get(text[slice(*m.span(5))].replace("\ufdd0", "k").lower(), -1)
            if scale < 0:
                raise UnreadableAmount
            value *= 10**scale
        before, after = text[max(0, at - 80) : at], text[end : end + 60]
        named = _NAME.search(before)
        name = named[1] if named else None
        if m[1]:
            unit = _unit_of("usd" if m[1] == "$" else "eur")
        else:
            unit = _unit_of(text[slice(*m.span(6))]) if m[6] else None
        out.append(Amount(
            value=value, unit=unit or _unit_near(name, after), name=name, word=m[2] is None,
            article=m[4] is not None and _ARTICLE.search(m[4]) is not None, scaled=m[5] is not None,
            digits=_decimals(m[2]), scale=scale, at=at, end=end, before=before, after=after,
        ))
    return out


def _decimals(written: str | None) -> int:
    parts = (written or "").split(".")
    return len(_NOT_DIGIT.sub("", parts[1])) if len(parts) > 1 else 0


# "per day", "a year", "daily", "/s": the time that a rate belongs to.
_PERIODS = {
    word: period
    for period, words in {
        "second": "second sec s", "minute": "minute min", "hour": "hour hr h hourly", "day": "day d daily", "week": "week weekly",
        "month": "month monthly", "year": "year yr y annum annually yearly annual", "block": "block", "epoch": "epoch",
    }.items()
    for word in words.split()
}
_RATE = rx(r"^[^.;,\n]{0,24}?(?:\b(?:per|each|every|an?) |\/\s?|\b(?=(?:hourly|daily|weekly|monthly|yearly|annually)\b))([a-z]+)\b", "i")


def _period_of(q: Amount) -> str | None:
    m = _RATE.search(q.after)
    return _PERIODS.get(m[1].lower()) if m else None


def _equal(a: Amount, b: Amount) -> bool:
    return a.dim == b.dim and any(x in b.bases for x in a.bases)


def _same_or_equal(a: Amount, q: Amount) -> bool:
    """The same quantity, or the same number when one of the two has no unit."""
    return _equal(a, q) or (a.value == q.value and (not a.dim or not q.dim))


# --- texts that hold digits and are compared by their own rule -----------------------------------------------------------

ADDRESS = rx(r"\b0x[\da-f]{2,64}(?:(?:…|\.{2,3})[\da-f]{2,40})?", "i")
VERSION = rx(r"(?<![\w.])(?:v|version |release )(\d+(?:\.\d+)*)(?![\w]|\.\d)", "i")
# A number with two or more dots is a version, with or without the word: 1.4.0.
_BARE = rx(r"(?<![\w.])\d+\.\d+\.\d+(?:\.\d+)*(?![\w]|\.\d)")
_RANGE = rx(r"[\^~]\s?\d|[<>]=?\s?\d|\b\d+(?:\.\d+)*\.x\b|\b(?:or later|and later|or newer|or earlier|and earlier|and above|and below|through|range)\b", "i")
CLOCK = rx(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d(?:\.\d+)?)?\s?(UTC|GMT|Z|CET|CEST|BST|EST|EDT|PST|PDT|JST|SGT|IST|[+-]\d\d:?\d\d)?(?![\d:])")
_ZONE = {"UTC": 0, "GMT": 0, "Z": 0, "CET": 60, "CEST": 120, "BST": 60, "EST": -300, "EDT": -240, "PST": -480, "PDT": -420, "JST": 540, "SGT": 480, "IST": 330}
_NAMED_ZONE = rx(r"\bUTC\s?([+-]\d{1,2})\b")
_DAY_MINUTES = 1440


def _clocks(s: str) -> list[tuple[int, int | None]]:
    """(minute of the day, offset of the zone in minutes)"""
    out = []
    for m in CLOCK.finditer(s):
        zone = m[3]
        offset = None if not zone else _ZONE.get(zone)
        if zone and offset is None:
            offset = (-1 if zone[0] == "-" else 1) * (int(zone[1:3]) * 60 + int(zone[-2:]))
        out.append((int(m[1]) * 60 + int(m[2]), offset))
    return out


def clock_check(claim: str, cited: str) -> Finding | None:
    said = _clocks(claim)
    have = _clocks(cited) if said else []
    for minute, offset in said:
        if any(m == minute and (o == offset or offset is None) for m, o in have):
            continue
        if offset is not None and any(o is not None and (m - o - minute + offset) % _DAY_MINUTES == 0 for m, o in have):
            return {"question": "value_was_converted"}
        # The source names another zone, for example "Tokyo (UTC+9)".
        zones = [int(m[1]) * 60 for m in _NAMED_ZONE.finditer(cited)]
        if offset is None and any(o is not None and (m - o + z - minute) % _DAY_MINUTES == 0 for m, o in have for z in zones):
            return {"question": "value_was_converted"}
        if any(m == minute and o is None for m, o in have):
            return {"question": "time_zone_not_in_evidence"}
        return {"reason": "time_of_day_differs"}
    return None


_ZEROS = rx(r"(?:\.0+)+$")
# Names such as v3Router and swap_v2 carry a version too.
_IN_NAME = rx(r"(?:(?<![A-Za-z\d])v|(?<=[a-z\d])V)(\d+)(?=[A-Z_])|_v(\d+)\b")


def versions(s: str) -> list[str]:
    return [_ZEROS.sub("", m[1]) for m in VERSION.finditer(s)] + [m[1] or m[2] for m in _IN_NAME.finditer(s)]


def _dotted(version: str) -> str:
    return version.replace(".", r"\.")


def version_check(claim: str, quote: str, cited: str) -> Finding | None:
    """v1.4 and v1.4.0 are one version. A longer number in the claim says more than the evidence. A shorter one leaves something out."""
    in_quote, said = versions(quote), versions(claim)
    known, question = in_quote or versions(cited), None
    # A version that the source does not name can still lie in a range that it gives. Whether it does is for the reader.
    for m in _BARE.finditer(VERSION.sub(" ", claim)):
        v = m[0]
        if made(rf"(?<![\d.]){_dotted(_ZEROS.sub('', v))}(?:\.0)*(?!\d|\.\d)").search(cited):
            continue
        line = r"\.".join(v.split(".")[:2])
        if not _RANGE.search(cited) and not made(rf"(?<![\d.]){line}(?![\d.])").search(cited):
            return {"reason": "other_version"}
        question = "version_needs_a_reader"
    # A claim that compares two versions takes them from the whole passage.
    both = versions(cited) if len(set(said)) > 1 else []
    for v in said:
        if v in known or v in both:
            continue
        # "1.4.0" can stand in the source without the word version.
        if not in_quote and "." in v and made(rf"(?<![\d.]){_dotted(v)}(?:\.0)*(?![\d]|\.\d)").search(cited):
            question = "version_needs_a_reader"
        elif any(k.startswith(f"{v}.") for k in known):
            question = "version_shortened"
        else:
            return {"reason": "other_version"}
    if not said and in_quote:
        question = "version_left_out"
    return {"question": question} if question else None


# --- where a number of the claim can come from ---------------------------------------------------------------------------

_ABOUT = rx(r"(?:\b(?:about|around|roughly|approximately|approx\.?|circa|some|close to|near|just)|~|≈)\s*$", "i")
_OVER = rx(r"\b(?:over|more than|above|just over|upwards of)\s*$", "i")
_UNDER = rx(r"\b(?:nearly|almost|under|just under|less than|below)\s*$", "i")
# Words of a claim that say that its number is the result of a step of arithmetic.
_DIFFERENCE = rx(
    r"\b(?:by|difference|differs?|apart|gap|longer|shorter|more|less|fewer|higher|lower|larger|smaller|later|earlier|after|before|between"
    r"|remain\w*|left|headroom|margin|spread|extra|additional|lasts?|lasted|long|runs?|ran|took|takes)\b", "i")
_SUM = rx(r"\b(?:total\w*|together|combined|sum|altogether|in all|overall|adds? up|both|up to|cumulative\w*|at most|worst case|maximum)\b", "i")
_RATIO = rx(r"\b(?:times|half|third|quarter|twice|double[sd]?|triple[sd]?|fold|ratio|percent|share|portion|of the|%|per|each|every)\b|%", "i")
_FACTOR = {
    "half": Fraction(1, 2), "halved": Fraction(1, 2), "halves": Fraction(1, 2), "double": Fraction(2), "doubles": Fraction(2), "doubled": Fraction(2),
    "twice": Fraction(2), "triple": Fraction(3), "tripled": Fraction(3), "triples": Fraction(3), "thrice": Fraction(3),
}
_DAY = 86400 * _SECOND
_TABLE = rx(r"(?:\bin|\$|\busd|\beur) ?(thousands|millions|billions)\b", "i")
_MEASURED = rx(r"\b(?:measured|denominated|expressed|given|counted|specified|stored|values?|amounts?|(?:is|are)) in ([a-zµμΜ]+)\b", "i")
_DECIMALS = rx(r"\bdecimals?\b", "i")
_RAW_UNITS = rx(r"\b(?:base|smallest|raw|minor) units?\b", "i")
_TIME_WORD = rx(r"\b(milliseconds|seconds|minutes|hours|days)\b", "i")
_RATE_WORD = rx(r"\b(?:per|a|each|every)\b", "i")
_ABOUT_WORD = rx(r"\babout\b", "i")
_PLACES = rx(r"\bdecimals?\b\W{0,12}(\d{1,2})\b|\b(\d{1,2})[- ]decimals?\b|\b(?:1e|10\s?(?:\*\*|\^)\s?)(\d{1,2})\b", "i")
_POINTS = rx(r"\b(?:points?|pp|ppts?)\b", "i")
_OK: Finding = {}


def _ask(question: str) -> Finding:
    return {"question": question}


def _withhold(reason: str) -> Finding:
    return {"reason": reason}


def _within_a_twentieth(a: Fraction, b: Fraction) -> bool:
    return abs(a - b) * 20 <= b


def _origin(q: Amount, quoted: Sequence[Amount], cited: Sequence[Amount], claim: str, body: str, days: Sequence[int]) -> Finding | None:
    """Where the number can come from: {} for the evidence itself, a question, a reason against it, or None for nowhere."""
    known = [k for k in cited if not k.article]
    equal_digits = [k for k in known if k.value == q.value]
    if equal_digits and (wrong := _same_digits_other_meaning(q, equal_digits, body)):
        return wrong
    if any(k.unit_name == q.unit_name or (q.unit is None and not q.scaled) for k in equal_digits):
        return _OK
    if q.dim and any(k.dim and _equal(k, q) for k in known):
        return _ask("value_was_converted")
    if equal_digits:
        # The same digits. With another unit in the source they mean something else.
        if q.dim and all(k.dim for k in equal_digits):
            return _withhold("unit_differs")
        return _ask("unit_not_in_evidence") if q.dim else _OK
    if _converted(q, known, body):
        return _ask("value_was_converted")
    if q.dim == "time" and _duration(q, known, body):
        return _ask("value_was_calculated")
    if _smallest_unit(q, known, body):
        return _ask("value_was_converted")
    if _rounded(q, known):
        return _ask("value_was_rounded")
    # One step of arithmetic on numbers of the quote, when the claim says that it is one.
    sources = [quoted, known] if len(known) <= 8 and quoted else [quoted or known]
    if any(_calculated(q, s[:10], claim) for s in sources):
        return _ask("value_was_calculated")
    if q.dim == "time" and len(days) > 1 and any((a - b) * _DAY in q.bases for a in days for b in days if a > b):
        return _ask("value_was_calculated")
    return None


def _same_digits_other_meaning(q: Amount, equal_digits: Sequence[Amount], body: str) -> Finding | None:
    mine = _period_of(q)
    if mine and all((p := _period_of(k)) and p != mine for k in equal_digits):
        return _withhold("unit_differs")
    if not q.dim or any(k.dim for k in equal_digits):
        return None
    # The source says in words what its bare numbers mean.
    note = _MEASURED.search(body)
    unit = _unit_of(note[1]) if note else None
    if unit and unit.dim != q.dim:
        return _withhold("unit_differs")
    in_raw_units = q.unit_name in ("usd", "eth", "tokens") and _DECIMALS.search(body) and _RAW_UNITS.search(body)
    if not q.scaled and (_TABLE.search(body) or in_raw_units):
        return _withhold("scale_not_applied")
    return None


def _converted(q: Amount, known: Sequence[Amount], body: str) -> bool:
    bare = [k for k in known if not k.dim]
    if q.dim == "ratio" and any(k.value <= 1 and k.value * 10000 in q.bases for k in bare):
        return True
    if q.dim != "time" or not bare:
        return False
    # A bare number, and the unit in a comment of the same passage: "// seconds".
    sizes = {_unit_of(m[1]).sizes[0] for m in _TIME_WORD.finditer(body)}  # type: ignore[union-attr]
    return any(k.value * size in q.bases for size in sizes for k in bare)


def _duration(q: Amount, known: Sequence[Amount], body: str) -> bool:
    """Between two clock times, or a number of blocks at a time for each block."""
    clocks = _clocks(body)
    for i, (minute, offset) in enumerate(clocks):
        for j, (other, other_offset) in enumerate(clocks):
            if i != j and offset == other_offset and (minute - other) % _DAY_MINUTES * 60 * _SECOND in q.bases:
                return True
    about = _ABOUT.search(q.before) or _ABOUT_WORD.search(q.before[-20:])
    counts = [n for n in known if n.dim in ("blocks", "slots", "epochs")]
    rates = [t for t in known if t.dim == "time" and _RATE_WORD.search(t.after[:12])] if counts else []
    products = [n.value * t.bases[0] for n in counts for t in rates]
    return any(x == y or (about and _within_a_twentieth(x, y)) for y in products for x in q.bases)


def _smallest_unit(q: Amount, known: Sequence[Amount], body: str) -> bool:
    """Amounts in the smallest unit of a token, when the source says how many decimals it has, or a table in thousands."""
    for m in _PLACES.finditer(body):
        factor = 10 ** int(m[1] or m[2] or m[3])
        if any(not k.dim and k.value / factor == q.value for k in known):
            return True
    table = _TABLE.search(body)
    return table is not None and any(k.value * 10 ** _SCALE[table[1][:-1].lower()] == q.value for k in known)


def _rounded(q: Amount, known: Sequence[Amount]) -> bool:
    """A rounded number has to say so, or to carry a word such as "million", and then it has to round correctly."""
    pairs = [(a, b) for k in known if k.dim == q.dim for b in k.bases for a in q.bases]
    about, over, under = _ABOUT.search(q.before), _OVER.search(q.before), _UNDER.search(q.before)
    if (about or over or under) and any(_within_a_twentieth(a, b) and (not over or b > a) and (not under or b < a) for a, b in pairs):
        return True
    if not q.scaled and q.digits == 0:
        return False
    step = Fraction(10**q.scale if q.scaled else 1, 10**q.digits) * (q.unit.sizes[0] if q.unit else 1)
    return any(a != b and abs(a - b) * 2 <= step for a, b in pairs)


def _calculated(q: Amount, src: Sequence[Amount], claim: str) -> bool:
    difference, total, ratio = _DIFFERENCE.search(claim), _SUM.search(claim), _RATIO.search(claim)
    # 40% to 50% is ten percentage points. As a percentage of the start it is 25.
    points = q.dim != "ratio" or q.unit_name == "bps" or _POINTS.search(claim)
    factors = ratio or total or (q.dim == "ratio" and difference)
    want = q.bases
    for i, a in enumerate(src):
        for j, b in enumerate(src):
            if i == j:
                continue
            a0, b0, alike = a.bases[0], b.bases[0], a.dim == b.dim
            if alike and (a.dim == q.dim or (not q.dim and not q.word)):
                if points and difference and a0 - b0 in want:
                    return True
                if total and i < j and a0 + b0 in want:
                    return True
            if not factors:
                continue
            if alike and b0 and not q.dim and a0 / b0 == q.value:
                return True
            if alike and b0 and q.dim == "ratio" and (a0 / b0 * 10000 in want or abs((a0 - b0) / b0) * 10000 in want):
                return True
            if i < j and (not a.dim or not b.dim) and (a.dim or b.dim) == q.dim and a0 * b0 in want:
                return True
    return bool(len(src) > 2 and total and src[0].dim == q.dim and all(k.dim == q.dim for k in src) and sum(k.bases[0] for k in src) in want)


_BRACKETS = rx(r"[[({]([^\][(){}]{3,400})[\])}]")
_COMMAS = rx(r"((?:[^\s,.;:]+(?: [^\s,.;:]+){0,4}, ){1,12})(?:and |or )?[^\s,.;:]+")
_AND = rx(r"((?:[^\s,.;:]+(?: [^\s,.;:]+){0,4}, )*)[^\s,.;:]+ (?:and|or) [^\s,.;:]+")
_SEMICOLONS = rx(r":([^:.\n]*;[^:.\n]*)")
_BULLET = rx(r"^\s*(?:[-*]|\d+[.)]) ", "m")


def _list_sizes(s: str) -> set[int]:
    """Sizes of the lists in the text: [a, b, c], "a, b and c", or lines with bullets."""
    out = {sum(1 for x in m[1].split(",") if trim(x)) for m in _BRACKETS.finditer(s)}
    out |= {len(m[1].split(", ")) for m in _COMMAS.finditer(s)}
    out |= {len(m[1].split(", ")) + 1 for m in _AND.finditer(s)}
    out |= {sum(1 for x in m[1].split(";") if trim(x)) for m in _SEMICOLONS.finditer(s)}
    if bullets := sum(1 for _ in _BULLET.finditer(s)):
        out.add(bullets)
    return out


_LONG_WORD = js(r"[\p{L}\p{N}_-]{4,}")
_LINES = rx(r"\n|; ")


def _named_lines(q: Amount, cited: str) -> bool:
    """ "Of the two wstETH markets": two lines of the source name wstETH."""
    lines = [fold(line) for line in _LINES.split(cited)]
    names = [fold(units(m[0]).removesuffix("s")) for m in _LONG_WORD.finditer(joined(q.after))][:2]
    return any(sum(stands_alone(line, w, after=False) for line in lines) == q.value for w in names)


_ROW = rx(r"^[\s\-*|>\"'`]*([A-Za-z_][\w ./()-]{0,40}?)[\"'`]?\s*(?:[:|]|=(?![=>]))\s*(.*)$")
_ROW_WORD = rx(r"[\w.-]+")


def _rows(cited: str) -> list[tuple[list[str], list[Amount]]]:
    """Rows such as "rETH market: borrow cap 2,500", each with the words that not every row has."""
    rows = []
    for line in cited.split("\n"):
        m = _ROW.search(line)
        if m and (found := amounts(f"{m[1]}: {m[2]}")):
            rows.append((_ROW_WORD.findall(m[1]), found))
    if len(rows) < 2:
        return []
    everywhere = set(rows[0][0]).intersection(*(words for words, _ in rows))
    own = [([w for w in words if len(w) > 1 and w not in everywhere], found) for words, found in rows]
    return [r for r in own if r[0]]


def _other_row(claim: str, rows: list[tuple[list[str], list[Amount]]], q: Amount) -> bool:
    """The claim names one row, and the number stands only in another one."""
    named = [all(stands_alone(claim, w) for w in words) for words, _ in rows]
    has = [any(_same_or_equal(k, q) for k in found) for _, found in rows]
    if not any(has) or any(n and h for n, h in zip(named, has, strict=True)):
        return False
    return any(n and not h and any(k.dim == q.dim for k in found) for n, h, (_, found) in zip(named, has, rows, strict=True))


# --- limits --------------------------------------------------------------------------------------------------------------

_LEAST = rx(r"\b(?:at least|minimum|min|no less than|not less than|no fewer than|or more|or higher|or later|and up|floor|lower bound|starts at)\b|>=|≥", "i")
_MOST = rx(
    r"\b(?:at most|maximum|max|no more than|not more than|up to|cannot exceed|never exceeds?|or less|or fewer|(?:not|n't)(?: \w+){1,5} above"
    r"|cap(?:s|ped)?|ceiling|upper bound|limit(?:s|ed)? to)\b|<=|≤|(?:^|[_a-z])max(?:[_A-Z]|$)", "i")
_DEFAULT = rx(r"default", "i")
_TURNED = rx(
    r"\b(?:not|never|no|fail\w*|revert\w*|reject\w*|refus\w*|block\w*|liquidat\w*|den(?:y|ies|ied)|disallow\w*|forbid\w*|below|above|under|over"
    r"|exceed\w*|less|more|unless|until|throws?|errors?|stops?|paus\w*|skip\w*|ignor\w*)\b|[<>]", "i")
_SINCE = rx(r"\b(?:since|from|starting at|as of|after)(?: (?:block|epoch|slot))?\s*#?\s*$", "i")
_UNTIL = rx(r"\b(?:until|till|up to|through|ending at)(?: (?:block|epoch|slot))?\s*#?\s*$", "i")
_STATEMENT_END, _PART_END = rx(r"[.;\n](?:\s|$)"), rx(r"[.;,\n]")


def _around(s: str, q: Amount) -> str:
    """The words next to an amount, inside its own statement."""
    return f"{_STATEMENT_END.split(s[max(0, q.at - 45) : q.at])[-1]} # {_PART_END.split(s[q.end : q.end + 25])[0]}"


def _turned(around: str) -> bool:
    # Each mark is taken out once, so a second one still counts.
    return _TURNED.search(_MOST.sub(" ", _LEAST.sub(" ", around, count=1), count=1)) is not None


def _bound_check(claim: str, cited: str, q: Amount, known: Sequence[Amount]) -> Finding | None:
    theirs = [_around(cited, k) for k in known if _same_or_equal(k, q)]
    if not theirs:
        return None
    mine = _around(claim, q)
    lead = [k.before for k in known if _equal(k, q) or k.value == q.value]
    for own, other in ((_SINCE, _UNTIL), (_UNTIL, _SINCE)):
        if own.search(q.before) and all(other.search(b) for b in lead):
            return _withhold("time_direction_differs")
    low, high = _LEAST.search(mine) is not None, _MOST.search(mine) is not None
    if low != high and not _turned(mine):
        own, other = (_LEAST, _MOST) if low else (_MOST, _LEAST)
        if all(other.search(t) and not own.search(t) and not _turned(t) for t in theirs):
            return _withhold("bound_differs")
    unbounded = all(not _LEAST.search(t) and not _MOST.search(t) for t in theirs)
    if (low or high) and unbounded and not _DEFAULT.search(claim) and all(_DEFAULT.search(t) for t in theirs):
        return _withhold("default_shown_as_limit")
    if _DEFAULT.search(mine) and not _DEFAULT.search(cited):
        return _ask("default_not_in_evidence")
    return _ask("limit_needs_a_reader") if (low or high) and unbounded else None


# --- every number of a claim ---------------------------------------------------------------------------------------------

# "a minute and a half", "two and a half hours"
_AND_A_HALF_OF = rx(rf"\b(an?|{_WORD}) (hour|minute|day|week|month|year)s? and a half\b", "i")
_AND_A_HALF = rx(rf"\b({_WORD}) and a half\b", "i")
_HALF_AN_HOUR = rx(r"\bhalf an hour\b", "i")
_WRITTEN = rx(r"(?<![[(,\d])\d{1,3}(?:,\d{3})+(?:\.\d+)*(?![\d\]),])|\d+(?:\.\d+)*")
_ONE = rx("^one$", "i")
_EXACTLY = rx(r"\b(?:exactly|precisely)\s*[$€]?$", "i")
_IN_WORDS = rx(r"\b(?:half|halve[sd]|doubled?|doubles|twice|tripled?|triples|thrice|dozens|hundreds|thousands|millions|billions|trillions?)\b", "i")
_LEFT_OVER = rx(r"\d+(?:\.\d+)*")


def _spoken(claim: str) -> str:
    text = _AND_A_HALF_OF.sub(lambda m: f"{1 if _ARTICLE.search(m[1]) else _word_value(m[1])}.5 {m[2]}s", claim)
    text = _AND_A_HALF.sub(lambda m: f"{_word_value(m[1])}.5", text)
    return _HALF_AN_HOUR.sub("30 minutes", text)


def _blank(patterns: Iterable[regex.Pattern[str]], s: str) -> str:
    for p in patterns:
        s = p.sub(lambda m: " " * len(m[0]), s)
    return s


@dataclass(slots=True)
class Source:
    """What the numbers of a claim are compared with. mask(text) blanks what other rules compare, such as dates. days: those that the quote names."""

    quote: str
    cited: str
    mask: Callable[[str], str]
    days: Sequence[int]
    body: str = field(init=False)
    known: list[Amount] = field(init=False)
    quoted: list[Amount] = field(init=False)
    written: set[str] = field(init=False)
    readable: bool = field(init=False, default=True)
    _sizes: set[int] | None = field(init=False, default=None)
    _row_list: list[tuple[list[str], list[Amount]]] | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.body = self.clear(self.cited)
        try:
            self.known = amounts(self.body)
            self.quoted = [k for k in amounts(self.clear(self.quote)) if not k.article]
        except UnreadableAmount:
            self.readable, self.known, self.quoted = False, [], []
        self.written = {m[0].replace(",", "") for m in _WRITTEN.finditer(self.cited)}

    def clear(self, s: str) -> str:
        """Blanks what other rules compare."""
        return _blank((ADDRESS, CLOCK, VERSION, _BARE), self.mask(s))

    def list_sizes(self) -> set[int]:
        if self._sizes is None:
            self._sizes = _list_sizes(self.quote) | _list_sizes(self.cited)
        return self._sizes

    def rows(self) -> list[tuple[list[str], list[Amount]]]:
        if self._row_list is None:
            self._row_list = _rows(self.body)
        return self._row_list


def number_check(claim: str, source: Source) -> tuple[str | None, list[str]]:
    """Compares every number of a claim with the evidence. Returns (reason to withhold, questions)."""
    if not source.readable:
        return "unsupported_number", []
    try:
        questions: dict[str, None] = {}
        for finding in _number_findings(claim, source):
            if "reason" in finding:
                return finding["reason"], []
            if "question" in finding:
                questions[finding["question"]] = None
        return None, list(questions)
    except UnreadableAmount:
        return "unsupported_number", []


def _number_findings(claim: str, src: Source) -> Iterator[Finding]:
    said, left, done = src.clear(_spoken(claim)), [], 0
    for q in amounts(said):
        left += [said[done : q.at], " " * (q.end - q.at)]
        done = q.end
        own = trim(said[q.at : q.end])
        # "one" and "an hour" are often not counts. They are compared only when the quote gives an amount of the same kind.
        if (q.article or _ONE.search(own)) and not (q.dim and any(k.dim == q.dim for k in src.quoted)):
            continue
        yield _amount_finding(q, own, src, said)
        yield from _context_findings(q, said, src)
    yield from _factor_findings("".join(left) + said[done:], src)


def _amount_finding(q: Amount, own: str, src: Source, said: str) -> Finding:
    found = _origin(q, src.quoted, src.known, said, src.cited, src.days)
    if found is not None:
        return found
    if not q.dim:
        if q.word and made(rf"\b{own}\b", "i").search(src.cited):
            return _OK
        if not q.scaled and not q.word and own.replace(",", "") in src.written:
            return _OK
        if q.value.denominator == 1 and q.value <= 20 and (q.value in src.list_sizes() or (q.word and q.value > 1 and _named_lines(q, src.cited))):
            return _ask("count_needs_a_reader")
    return _withhold("unit_differs" if q.dim and any(k.value == q.value for k in src.known) else "unsupported_number")


def _context_findings(q: Amount, said: str, src: Source) -> Iterator[Finding]:
    # The claim gives a value to a name. The source gives that name another one.
    if q.name:
        given = [k for k in src.known if k.name == q.name]
        if given and all(_origin(q, [k], [k], said, src.cited, []) is None for k in given):
            yield _withhold("source_shows_another_value")
    if _other_row(said, src.rows(), q):
        yield _withhold("number_belongs_to_another_row")
    if _EXACTLY.search(q.before):
        like = [k for k in src.known if _equal(k, q) or k.value == q.value]
        if like and all(_ABOUT.search(k.before) for k in like):
            yield _withhold("precision_overstated")
    if bound := _bound_check(said, src.body, q, src.known):
        yield bound


def _factor_findings(left: str, src: Source) -> Iterator[Finding]:
    """Factors in words: "half", "twice". They need two numbers with that ratio, or the same word."""
    for m in _IN_WORDS.finditer(left):
        w = m[0]
        if made(rf"\b{w}\b", "i").search(src.cited):
            continue
        factor = _FACTOR.get(w.lower())
        near = _ABOUT.search(left[: made(rf"\b{w}\b").search(left).start()])  # type: ignore[union-attr]
        if factor is None or not _have_ratio(src.known[:12], factor, near is not None):
            yield _withhold("unsupported_number")
        yield _ask("value_was_calculated")
    # Digits inside a name, such as ERC20.
    if any(m[0] not in src.written for m in _LEFT_OVER.finditer(left)):
        yield _withhold("unsupported_number")


def _have_ratio(known: Sequence[Amount], factor: Fraction, near: bool) -> bool:
    for i, a in enumerate(known):
        for j, b in enumerate(known):
            if i != j and a.dim == b.dim and a.value and b.value:
                ratio = a.bases[0] / b.bases[0]
                if ratio == factor or (near and _within_a_twentieth(ratio, factor)):
                    return True
    return False


_MORE = rx(r"\b(?:greater|higher|larger|more|bigger|longer|above)\b(?! than(?: \w+){2,} )", "i")
_LESS = rx(r"\b(?:less|lower|smaller|fewer|shorter|below)\b", "i")
_DENIED = rx(r"\b(?:not|never|no)\b|n't", "i")
_COMPARES = rx(r"\b(?:is|are|was|were|than|above|below)\b", "i")
_BREAK = rx(r"[.;](?:\s|$)")
_FROM, _TO = rx(r"\bfrom\s*\$?$", "i"), rx(r"^\W*to\W*$", "i")
_UP = rx(r"\b(?:increase[sd]?|rose|raise[sd]?|grew|went up|climb(?:s|ed)|doubled)\b", "i")
_DOWN = rx(r"\b(?:decrease[sd]?|fell|drop(?:s|ped)|reduce[sd]?|lower(?:s|ed)|went down|cuts?|halved)\b", "i")


def order_check(claim: str) -> Finding | None:
    """Comparisons between two amounts of one claim, with their units: "500 ms is less than 1 s"."""
    found = amounts(claim)
    for x, y in pairwise(found):
        gap = claim[x.end : y.at]
        if (x.dim != y.dim and x.dim and y.dim) or len(gap) > 60 or _BREAK.search(gap):
            continue
        p, q = (x.bases[0], y.bases[0]) if x.dim and y.dim else (x.value, y.value)
        more, less = _MORE.search(gap) is not None, _LESS.search(gap) is not None
        if more != less and not _DENIED.search(gap) and (p <= q if more else p >= q) and _COMPARES.search(gap):
            return _withhold("comparison_is_wrong")
        lead = claim[max(0, x.at - 70) : x.at]
        if not _FROM.search(lead) or not _TO.search(gap):
            continue
        up, down = _UP.search(lead) is not None, _DOWN.search(lead) is not None
        if up != down and (p >= q if up else p <= q):
            return _withhold("comparison_is_wrong")
    return None
