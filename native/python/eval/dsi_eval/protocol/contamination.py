"""Overlap checks between evaluation splits, and between evaluation answers and any corpus for retrieval or training.

A finding always blocks; nothing is repaired. Input that cannot be checked is itself a finding.

Not detectable: paraphrase, translation, edits spread through short text, or leakage through data that is not given
to the scan. A clean scan is not proof of independence.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from functools import lru_cache
from types import MappingProxyType
from typing import Any

from ..core.canonical import MAX_SAFE, CanonicalError, canonical, digest, order, seal
from ..core.canonical import indented as readable
from ..core.times import utc_ms
from .notes import without_notes
from .values import MISSING, decimals, get, in_order, is_list, own, show, units

# Fixed settings. A gate accepts only a scan that used exactly these.
PARAMETERS: Mapping[str, Any] = MappingProxyType(
    {
        "near_duplicate": 0.6,
        "containment": 0.8,
        "shingle": 5,
        "min_contained_shingles": 8,
        "min_prompt_shingles": 4,
        "code_window": 14,
        "code_overlap": 0.8,
        "min_answer_chars": 16,
        "protected_split": "heldout",
        "tasks_in_corpus_block": True,
    }
)
NEAR, CONTAINED, OVERLAP = PARAMETERS["near_duplicate"], PARAMETERS["containment"], PARAMETERS["code_overlap"]
SHINGLE, WINDOW = PARAMETERS["shingle"], PARAMETERS["code_window"]
PROTECTED = PARAMETERS["protected_split"]
SCAN_SCHEMA = "dsi.contamination-scan/4"
CODES = (
    "canary_in_case", "exact_duplicate", "normalized_duplicate", "renamed_duplicate", "near_duplicate", "shared_prompt", "shared_family", "shared_root_cause",
    "shared_lineage", "temporal_order", "answer_in_corpus", "canary_in_corpus", "task_in_corpus", "input_invalid", "families_not_independent",
)  # fmt: skip

# Letters of other scripts that look like Latin ones.
_LOOKALIKE = str.maketrans("аеорсухіјѕԁһӏвкмнтαοεικνρτυχ", "aeopcyxijsdhlbkmhtaoeikvptux")
_SPACE = "\\t\\n\\v\\f\\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"  # white space of ECMAScript; that of Python differs

Finding = dict[str, Any]


def _class(*starts: str) -> str:
    """The inside of a character class for these Unicode categories."""
    wanted = [i for i in range(0x110000) if unicodedata.category(chr(i)).startswith(starts)]
    runs: list[list[int]] = []
    for i in wanted:
        if runs and runs[-1][1] == i - 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return "".join(f"\\U{a:08x}-\\U{b:08x}" for a, b in runs)


@dataclass(frozen=True)
class _Forms:
    """Patterns that need the Unicode tables. They are built once, on first use."""

    invisible: re.Pattern[str]
    separators: re.Pattern[str]
    token: re.Pattern[str]
    name: re.Pattern[str]


@lru_cache(maxsize=1)
def _forms() -> _Forms:
    letters, numbers = _class("L"), _class("N")
    quoted = "|".join(f"{q}(?:\\\\[^\\n\\r\u2028\u2029]|[^{q}\\\\])*{q}" for q in "\"'`")
    return _Forms(
        invisible=re.compile(f"[{_class('Cf')}]"),
        separators=re.compile(f"[^{letters}{numbers}]+"),
        token=re.compile(f"{quoted}|[0-9][A-Za-z0-9_.]*|[{letters}_$][{letters}{numbers}_$]*|[^{_SPACE}{letters}{numbers}_]"),
        name=re.compile(f"[{letters}_$]"),
    )


_ASCII_SEPARATORS = re.compile("[^a-z0-9]+")
_COMMENT = re.compile(r"/\*[\s\S]*?\*/|//[^\n]*")
_KEYWORDS = frozenset(
    "as async await break case catch class const continue default delete do else export extends false finally for from function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while yield".split()
)


def _fold(text: str) -> str:
    if text.isascii():
        return text.lower()
    return unicodedata.normalize("NFKC", _forms().invisible.sub("", text)).lower().translate(_LOOKALIKE)


def normalise(text: str) -> str:
    """Letters and digits in lower case, with one space in place of everything else."""
    folded = _fold(text)
    separators = _ASCII_SEPARATORS if folded.isascii() else _forms().separators
    return separators.sub(" ", folded).strip(" ")


def _token_kind(token: str) -> str:
    if token[0] in "\"'`":
        return "S"
    if token[0] in "0123456789":
        return "N"
    return f":{token}" if _forms().name.match(token) and token not in _KEYWORDS else token


def _tokens(code: str) -> list[str]:
    """Code tokens without comments and semicolons. Names keep a mark, so that they can be renumbered later."""
    return [_token_kind(t) for t in _forms().token.findall(_COMMENT.sub(" ", code)) if t != ";"]


def _renumber(tokens: Iterable[str]) -> str:
    names: dict[str, str] = {}
    return " ".join(names.setdefault(t, f"v{len(names)}") if t[0] == ":" and t != ":" else t for t in tokens)


def skeleton(code: str) -> str:
    """Names, strings and numbers replaced by position: a renamed copy has the same skeleton."""
    return _renumber(_tokens(code))


Shape = tuple[str, ...]


def _shapes(tokens: Sequence[str]) -> Iterable[Shape]:
    """Every window with one mark for all names. Two equal windows always have equal shapes."""
    marks = ["v" if t[0] == ":" and t != ":" else t for t in tokens]
    return zip(*(marks[k:] for k in range(WINDOW)), strict=False)


def _windows(tokens: Sequence[str], wanted: AbstractSet[Shape] | None = None) -> set[str]:
    """`wanted` skips windows whose shape cannot match. That is only a saving for long documents."""
    return {_renumber(tokens[i : i + WINDOW]) for i, shape in enumerate(_shapes(tokens)) if wanted is None or shape in wanted}


def code_windows(code: str) -> set[str]:
    """The skeleton of every window of tokens, so that a renamed copy is found inside a longer text too."""
    return _windows(_tokens(code))


def _runs_of_words(normal: str) -> set[str]:
    words = normal.split(" ")
    return {" ".join(words[i : i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}


def shingles(text: str) -> set[str]:
    return _runs_of_words(normalise(text))


def jaccard(a: AbstractSet[str], b: AbstractSet[str]) -> float:
    if not a or not b:
        return 0.0
    shared = len(a & b)
    return shared / (len(a) + len(b) - shared)


def _within(part: AbstractSet[str], whole: AbstractSet[str]) -> float:
    """Share of `part` that is found in `whole`."""
    return len(part & whole) / len(part) if part else 0.0


def case_record(slot: Mapping[str, Any], task: Mapping[str, Any]) -> dict[str, Any]:
    """The comparable view of a case."""
    files = task["input"].get("files")
    code = [files[path] for path in in_order(files)] if files else []
    prompt = without_notes(task["prompt"])
    text = "\n".join(code) if files else canonical(task["input"])
    return {**{k: slot[k] for k in ("id", "split", "family", "root_cause", "lineage", "as_of")}, "prompt": prompt, "text": f"{prompt}\n{text}", "code": code}


@dataclass(frozen=True)
class Features:
    """What every comparison uses, computed once per case."""

    exact: str
    norm: str
    shingles: set[str]
    prompt_norm: str
    prompt_shingles: set[str]
    skeletons: set[str]
    windows: set[str]
    labels: tuple[str, str, str]


def features(case: Mapping[str, Any]) -> Features:
    code = [_tokens(c) for c in case.get("code") or []]
    norm, prompt_norm = normalise(case["text"]), normalise(case.get("prompt") or "")
    return Features(
        exact=digest(case["text"]),
        norm=norm,
        shingles=_runs_of_words(norm),
        prompt_norm=prompt_norm,
        prompt_shingles=_runs_of_words(prompt_norm),
        skeletons={s for s in map(_renumber, code) if s},
        windows=set().union(*map(_windows, code)),
        labels=(normalise(case["family"]), normalise(case["root_cause"]), normalise(case["lineage"])),
    )


def _likeness(a: Features, b: Features) -> tuple[str, float | None] | None:
    """The strongest way in which two texts are alike."""
    if a.exact == b.exact:
        return "exact_duplicate", None
    if a.norm == b.norm:
        return "normalized_duplicate", None
    windows = min(len(a.windows), len(b.windows))
    if not a.skeletons.isdisjoint(b.skeletons) or (windows and len(a.windows & b.windows) / windows >= OVERLAP):
        return "renamed_duplicate", None
    if not a.shingles.isdisjoint(b.shingles):
        near, small = jaccard(a.shingles, b.shingles), min(len(a.shingles), len(b.shingles))
        inside = len(a.shingles & b.shingles) / small if small >= PARAMETERS["min_contained_shingles"] else 0.0
        if near >= NEAR or inside >= CONTAINED:
            return "near_duplicate", decimals(max(near, inside), 3)
    if a.prompt_norm and (a.prompt_norm == b.prompt_norm or jaccard(a.prompt_shingles, b.prompt_shingles) >= NEAR):
        return "shared_prompt", None
    return None


def resemblance(a: Features, b: Features) -> list[tuple[str, float | None]]:
    """Why two cases must not sit in different splits, as pairs of code and detail."""
    alike = _likeness(a, b)
    found = [alike] if alike else []
    return found + [(code, None) for code, x, y in zip(("shared_family", "shared_root_cause", "shared_lineage"), a.labels, b.labels, strict=True) if x == y]


def _integer(text: str) -> int | float:
    value = int(text) if len(text) < 18 else float(text)
    return value if abs(value) <= MAX_SAFE else float(value)


def _no_constant(_: str) -> Any:
    raise ValueError("not JSON")


def _parse(text: str) -> Any:
    """Reads JSON as the reference did, or gives MISSING. It is lenient on purpose: one odd value must not hide the rest."""
    try:
        return json.loads(text, parse_int=_integer, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return MISSING


_BRACKETS = re.compile(r'"(?:\\(?:[\s\S]|\Z)|[^"\\])*(?:"|\Z)|[{}\[\]]')  # a string that never ends hides the rest


def _closing(text: str, start: int, known: dict[int, int]) -> int | None:
    """Where the bracket at `start` closes. Every inner pair on the way is remembered in `known`."""
    if start in known:
        return known[start]
    stack: list[int] = []
    for token in _BRACKETS.finditer(text, start):
        if token[0] in ("{", "["):
            stack.append(token.start())
        elif token[0] in ("}", "]"):
            known[stack.pop()] = token.start()
            if not stack:
                return token.start()
    known.update(dict.fromkeys(stack, -1))
    return None


def _json_values(text: str) -> list[Any]:
    """JSON values in a text: the whole text, or each balanced {…} or […] part."""
    whole = _parse(text)
    if isinstance(whole, dict | list):
        return [whole]
    found: list[Any] = []
    known: dict[int, int] = {}
    i = 0
    opening = re.compile(r"[{\[]")
    while bracket := opening.search(text, i):
        i = bracket.start() + 1
        end = _closing(text, bracket.start(), known)
        if end is None or end < 0:
            continue
        value = _parse(text[bracket.start() : end + 1])
        if isinstance(value, dict | list):
            found.append(value)
            i = end + 1
    return found


def _bare(text: str) -> str:
    """Letters and digits only, so that a line break or another dash does not hide a canary."""
    return re.sub("[^a-z0-9]", "", _fold(re.sub("%2[dD]", "-", text)))


def _is_canary(value: Any) -> bool:
    """A canary is one long token. Blank or short text cannot be searched for."""
    return isinstance(value, str) and re.fullmatch("[A-Za-z0-9_-]{16,}", value) is not None and len(_bare(value)) >= 16


def _digest_or_none(value: Any) -> str | None:
    """NaN, or a value nested too deeply, has no canonical form. It equals no answer."""
    try:
        return digest(value)
    except (CanonicalError, RecursionError):
        return None


@dataclass(frozen=True)
class _Answer:
    """One expected answer, prepared for the search."""

    id: str
    canary: str | None  # letters and digits only; None when there is no usable one
    value: str | None = None
    texts: tuple[str, ...] = ()
    code: tuple[tuple[str, str, set[str]], ...] = ()  # flat text, skeleton and windows of each file
    shapes: frozenset[Shape] = frozenset()
    keys: frozenset[str] | None = None


def _prepare(answer: Mapping[str, Any]) -> _Answer:
    canary = _bare(answer["canary"]) if _is_canary(answer.get("canary")) else None
    if answer["type"] == "repair":
        code = [_tokens(t) for t in answer["reference"].values()]
        return _Answer(answer["id"], canary, code=tuple((" ".join(t), _renumber(t), _windows(t)) for t in code), shapes=frozenset(s for t in code for s in _shapes(t)))
    expected = answer["expected"]
    texts = [normalise(t) for t in (canonical(expected), readable(expected))]
    long = tuple(dict.fromkeys(t for t in texts if units(t) >= PARAMETERS["min_answer_chars"]))
    return _Answer(answer["id"], canary, digest(expected), long, keys=frozenset(expected) if isinstance(expected, Mapping) else None)


@dataclass
class _Corpus:
    """Everything readable in a document: its text, unescaped text, and the strings and values inside JSON."""

    fields: AbstractSet[frozenset[str] | None]
    shapes: AbstractSet[Shape]
    strings: list[str]
    values: set[str | None] = field(default_factory=set)

    @classmethod
    def of(cls, text: str, answers: Sequence[_Answer]) -> _Corpus:
        view = cls({a.keys for a in answers if a.value}, frozenset().union(*(a.shapes for a in answers)), [text])
        for value in _json_values(text):
            view._walk(value, 0)
        # Quoted strings in prose or logs, and escaped text without its quotes.
        for quoted in re.findall('"(?:\\\\[^\\n\\r\u2028\u2029]|[^"\\\\])*"', text):
            if "\\" in quoted and units(quoted) > 40 and isinstance(inner := _parse(quoted), str):
                view.strings.append(inner)
        if re.search(r'\\[nrt"]', text):
            view.strings.append(re.sub(r"\\r|\\n|\\t", " ", text).replace('\\"', '"'))
        view._read()
        return view

    def _walk(self, value: Any, depth: int) -> None:
        if depth > 200:
            return
        if isinstance(value, str):
            self.strings.append(value)
        elif isinstance(value, dict | list):
            # Only a value with the fields of an answer can equal one, so only that needs a digest.
            if (frozenset(value) if isinstance(value, dict) else None) in self.fields:
                self.values.add(_digest_or_none(value))
            for inner in value.values() if isinstance(value, dict) else value:
                self._walk(inner, depth + 1)

    def _read(self) -> None:
        normal, code = [normalise(s) for s in self.strings], [_tokens(s) for s in self.strings]
        self.shingles = set().union(*map(_runs_of_words, normal))
        self.raw = _bare("\n".join(self.strings))
        self.norm = f" {' | '.join(normal)} "
        self.windows = set().union(*(_windows(t, self.shapes) for t in code))
        self.skeletons = set(map(_renumber, code))
        self.flat = " | ".join(" ".join(t) for t in code)

    def holds_answer(self, answer: _Answer) -> bool:
        if answer.value is None:
            return any(flat in self.flat or shape in self.skeletons or (windows and _within(windows, self.windows) >= OVERLAP) for flat, shape, windows in answer.code)
        return answer.value in self.values or any(t in self.norm for t in answer.texts)

    def holds_task(self, f: Features) -> bool:
        if f.norm in self.norm or (units(f.prompt_norm) >= 40 and f.prompt_norm in self.norm):
            return True
        parts = ((f.shingles, PARAMETERS["min_contained_shingles"]), (f.prompt_shingles, PARAMETERS["min_prompt_shingles"]))
        return any(len(part) >= least and _within(part, self.shingles) >= CONTAINED for part, least in parts)


def _filled(value: Any) -> bool:
    return isinstance(value, str) and re.search(f"[^{_SPACE}]", value) is not None


def _missing_fields(case: Any) -> list[str]:
    missing = [k for k in ("id", "split", "family", "root_cause", "lineage", "text") if not _filled(own(case, k))]
    if utc_ms(get(case, "as_of")) is None:
        missing.append("as_of")
    code, prompt = own(case, "code"), own(case, "prompt")
    if code is not MISSING and not (is_list(code) and all(isinstance(c, str) for c in code)):
        missing.append("code")
    if prompt is not MISSING and not isinstance(prompt, str):
        missing.append("prompt")
    return missing


def _usable(answer: Any, ids: AbstractSet[str]) -> bool:
    if not _filled(own(answer, "id")) or answer["id"] not in ids:
        return False
    if answer.get("type") == "repair":
        reference = answer.get("reference")
        return isinstance(reference, Mapping) and bool(reference) and all(isinstance(t, str) for t in reference.values())
    expected = answer.get("expected")
    return answer.get("type") == "json" and isinstance(expected, Mapping | list | tuple) and _digest_or_none(expected) is not None


Report = Callable[..., None]


def _compare_cases(cases: Sequence[tuple[Mapping[str, Any], Features]], add: Report) -> None:
    times = {as_of: utc_ms(as_of) or 0 for as_of in {c["as_of"] for c, _ in cases}}
    for i, (a, fa) in enumerate(cases):
        for b, fb in cases[i + 1 :]:
            if a["split"] == b["split"]:
                # Two protected families that share a text, a cause or a lineage are one family. Counting them as two would fake the sample size.
                if a["split"] == PROTECTED and a["family"] != b["family"] and (same := resemblance(fa, fb)):
                    add("families_not_independent", a["id"], b["id"], ",".join(code for code, _ in same))
                continue
            for code, detail in resemblance(fa, fb):
                add(code, a["id"], b["id"], detail)
            if PROTECTED in (a["split"], b["split"]):
                # Protected cases must postdate everything a system could have been built on.
                held, seen = (a, b) if a["split"] == PROTECTED else (b, a)
                if times[held["as_of"]] <= times[seen["as_of"]]:
                    add("temporal_order", held["id"], seen["id"], f"{held['as_of']} <= {seen['as_of']}")


def scan(*, cases: Any, answers: Any = (), corpora: Any = (), scanned_by: str | None = None, scanned_at: str | None = None) -> dict[str, Any]:
    """A sealed report. `clean` is true only when every input could be read and nothing was found."""
    findings: list[Finding] = []

    def add(code: str, a: str | None = None, b: str | None = None, detail: Any = None) -> None:
        findings.append({"code": code, "a": a, "b": b, "detail": detail})

    def listed(value: Any, what: str) -> Sequence[Any]:
        if is_list(value):
            return list(value)
        add("input_invalid", detail=what)
        return []

    def name(value: Any) -> str | None:
        return value["id"] if _filled(own(value, "id")) else None

    if scanned_at is not None and utc_ms(scanned_at) is None:
        add("input_invalid", detail="scan time")
    if not is_list(cases) or not cases:
        add("input_invalid", detail="no cases")
    good: list[tuple[Mapping[str, Any], Features]] = []
    for case in cases if is_list(cases) else ():
        if missing := _missing_fields(case):
            add("input_invalid", name(case), detail=",".join(missing))
        else:
            good.append((case, features(case)))
    ids = {case["id"] for case, _ in good}
    if len(ids) != len(good):
        add("input_invalid", detail="duplicate case ids")
    _compare_cases(good, add)

    usable: list[Mapping[str, Any]] = []
    for answer in listed(answers, "answers"):
        if _usable(answer, ids):
            usable.append(answer)
        else:
            add("input_invalid", name(answer), detail="answer")
    prepared = [_prepare(a) for a in usable]
    # A private canary in any other case shows that the case was made from it.
    plain = [(case["id"], _bare(case["text"])) for case, _ in good]
    for a in prepared:
        for case_id, text in plain:
            if a.canary and case_id != a.id and a.canary in text:
                add("canary_in_case", a.id, case_id)

    documents = listed(corpora, "corpora")
    for document in documents:
        if not _filled(own(document, "id")) or not _filled(own(document, "text")):
            add("input_invalid", name(document), detail="corpus")
            continue
        view = _Corpus.of(document["text"], prepared)
        for a in prepared:
            if a.canary and a.canary in view.raw:
                add("canary_in_corpus", a.id, document["id"])
            if view.holds_answer(a):
                add("answer_in_corpus", a.id, document["id"])
        for case, f in good:
            if view.holds_task(f):
                add("task_in_corpus", case["id"], document["id"])

    findings.sort(key=lambda f: order(f"{f['code']}|{show(f['a'])}|{show(f['b'])}"))
    records = [case for case, _ in good]
    return seal(
        {
            "schema": SCAN_SCHEMA,
            "clean": not findings,
            "findings": findings,
            "scanned_by": scanned_by,
            **({"scanned_at": scanned_at} if scanned_at is not None else {}),
            "checked": _checked(records, usable, documents),
            "parameters": dict(PARAMETERS),
        }
    )


def _checked(cases: Sequence[Mapping[str, Any]], answers: Sequence[Mapping[str, Any]], documents: Sequence[Any]) -> dict[str, Any]:
    """What the scan looked at, so that a gate can see whether it was the right thing."""
    protected = [c for c in cases if c["split"] == PROTECTED]
    development = [c for c in cases if c["split"] == "development"]
    answer_ids = in_order({a["id"] for a in answers})
    return {
        "case_count": len(cases),
        "protected_ids": in_order(c["id"] for c in protected),
        "protected_digest": set_digest(protected),
        "development_digest": set_digest(development),
        "protected_families": len({c["family"] for c in protected}),
        "protected_partition": partition_digest(protected),
        "development_texts": _by_id([c["id"], digest(c["text"])] for c in development),
        "answer_ids": answer_ids,
        "corpora": _by_id([show(own(d, "id")), digest(show(own(d, "text")))] for d in documents),
        "corpus_count": len(documents),
        "answer_count": len(answer_ids),
        "without_canary": _without_canary(protected, answers),
        "answers_not_searchable_as_text": sum(not _searchable(a) for a in answers),
    }


def _by_id(rows: Iterable[list[str]]) -> list[list[str]]:
    return sorted(rows, key=lambda row: order(row[0]))


def _searchable(answer: Mapping[str, Any]) -> bool:
    """A shorter answer is found only through its canary, as a JSON value or with its task."""
    return answer["type"] == "repair" or units(normalise(canonical(answer["expected"]))) >= PARAMETERS["min_answer_chars"]


def _without_canary(cases: Sequence[Mapping[str, Any]], answers: Sequence[Mapping[str, Any]]) -> list[str]:
    """Protected cases without a canary of their own, in their text and with their answer.

    A paraphrase shares no text with its case. Only a canary that was copied along gives it away.
    """
    uses = Counter(_bare(a["canary"]) for a in answers if _is_canary(a.get("canary")))
    canary_of = {a["id"]: a.get("canary") for a in answers}

    def bad(case: Mapping[str, Any]) -> bool:
        canary = canary_of.get(case["id"])
        if canary is None or not _is_canary(canary):
            return True
        return uses[_bare(canary)] > 1 or _bare(canary) not in _bare(case["text"])

    return in_order(c["id"] for c in cases if bad(c))


def answers_covered(report: Any, ids: Iterable[str]) -> bool:
    """True when the scan looked for the answer of every one of these cases. A count alone could hide which were left out."""
    seen = get(report, "checked", "answer_ids")
    return is_list(seen) and all(i in seen for i in ids)


def partition_digest(records: Iterable[Mapping[str, Any]]) -> str:
    """Which cases belong together, without the names of the families. records: [{id, family}]"""
    groups: dict[str, list[str]] = {}
    for r in records:
        groups.setdefault(r["family"], []).append(r["id"])
    return digest(sorted((in_order(ids) for ids in groups.values()), key=lambda ids: order(ids[0])))


def set_digest(records: Iterable[Mapping[str, Any]]) -> str:
    """Identifies a set of case records by content."""
    return digest(_by_id([c["id"], digest(c["text"])] for c in records))
