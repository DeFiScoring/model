"""Checks a generated explanation against a deterministic fact record.

A draft is a list of typed claims with text. For each claim the checker computes the fact again and builds every
sentence that may state it; the text must be one of them, letter for letter. A writer can choose facts, order and
phrasing, and nothing else, so advice, certainty, causes, other names and instructions copied from evidence have no
way in. A refused draft is replaced by the template. An unusable record has no explanation at all.

The record is not trusted either. Every value must be stated by the evidence that it cites, with its time, and the
glossary of the caller fixes the label and unit of every field and the name of every subject. The evidence lies inside
the record: whoever writes both can still state a wrong number consistently.
"""

from __future__ import annotations

import operator
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from fractions import Fraction
from typing import Any

from ..core.canonical import CanonicalError, digest, order, seal
from ..core.exact import exact, fixed, is_exact
from ..core.times import utc_ms
from ..finance.values import MISSING, get, keys, known, whole

RELATION: dict[str, tuple[str, Callable[[Any, Any], bool]]] = {"below": ("is below", operator.lt), "above": ("is above", operator.gt), "equal": ("is equal to", operator.eq)}
CHANGE = {"rose": 1, "fell": -1, "unchanged": 0}
UNITS = ("ratio", "USD", "percent", "points")
MOST_DECIMALS = 36
_LABEL = re.compile(r"[a-z]+( [a-z]+)*")
_NUMBER = re.compile(r"[$-]*0[0.,:TZ-]*%?")
Record = Mapping[str, Any]


def _is_label(v: Any) -> bool:
    return isinstance(v, str) and _LABEL.fullmatch(v) is not None


def _is_name(v: Any) -> bool:
    """Words of letters, each with a capital first."""
    words = v.split(" ") if isinstance(v, str) else [""]
    return all(w and unicodedata.category(w[0]) == "Lu" and all(unicodedata.category(c)[0] == "L" for c in w) for w in words)


def _fixed(f: Record) -> str:
    return fixed(exact(f["value"]), f["decimals"], "half_away")


def _shown(f: Record) -> Fraction:
    """The number that a reader sees. A comparison must also hold for it."""
    return exact(_fixed(f))


def render_value(f: Record) -> str:
    """The one accepted form: the declared decimals, rounded half away from zero, with the unit, and "about" when rounding changed the value."""
    written = _fixed(f)
    whole_part, _, rest = written.removeprefix("-").partition(".")
    about = "" if exact(written) == exact(f["value"]) else "about "
    body = f"{int(whole_part):,}" + (f".{rest}" if rest else "")
    return f"{about}{'-' if written.startswith('-') else ''}{'$' if f['unit'] == 'USD' else ''}{body}{'%' if f['unit'] == 'percent' else ''}"


def _states(content: Any, field: str, f: Record) -> bool:
    """Evidence states readings by field: {"readings": {field: {value, unit, at}}}. `at` is needed for a reading of a series. Anything else in it is ignored."""
    x = get(content, "readings", field)
    if not is_exact(get(x, "value")) or exact(x["value"]) != exact(f["value"]) or get(x, "unit") != f["unit"]:
        return False
    return "series" not in f or get(x, "at") == f["series"]["at"]


def _form_problems(f: Any, g: Any, others: Sequence[Any], as_of: int) -> set[str]:
    """Label, unit, decimals and series of one field. `series` marks readings of one quantity at different times; only those can rise or fall."""
    out, series = set(), get(f, "series")
    if not g or get(f, "label") != get(g, "label") or get(f, "unit") != get(g, "unit") or (series is not MISSING and known(series, "name") != known(g, "series")):
        out.add("label_not_in_glossary")
    if not _is_label(get(f, "label")) or get(f, "unit") not in UNITS or not whole(get(f, "decimals")) or f["decimals"] > MOST_DECIMALS:
        out.add("field_invalid")
    if series is MISSING:
        return out
    at = utc_ms(get(series, "at"))
    if not _is_label(get(series, "name")) or at is None or at > as_of:
        out.add("field_invalid")
    if any(get(o, "label") == get(series, "name") and get(o, "series", "name") != get(series, "name") for o in others):
        out.add("label_not_unique")
    return out


def _evidence_problems(r: Record, field: str, f: Record, now: int | None, as_of: int) -> set[str]:
    e = known(r["evidence"], f["evidence"]) if isinstance(f.get("evidence"), str) else None
    if not e:
        return {"evidence_missing"}
    out = set()
    if get(e, "tenant") != get(r, "tenant"):
        out.add("other_tenant")
    if get(e, "subject") != get(r, "subject"):
        out.add("evidence_for_other_subject")
    if get(e, "digest") != digest(known(e, "content")):
        out.add("evidence_changed")
    elif not _states(known(e, "content"), field, f):
        out.add("evidence_does_not_state_value")
    expires, dated = utc_ms(get(e, "expires_at")), utc_ms(get(e, "as_of"))
    if expires is None or now is None or expires <= now:
        out.add("evidence_stale")
    if dated is None or dated > as_of:
        out.add("evidence_after_record")
    return out


def record_problems(r: Any, *, tenant: Any, now: Any, glossary: Any = None) -> list[str]:
    """Why a record cannot support any explanation.

    glossary: {"fields": {field: {label, unit, series?}}, "subjects": {id: name}}. It comes from the caller, not from the record.
    """
    fields = known(r, "fields")
    if get(r, "schema") != "dsi.fact-record/1" or not isinstance(fields, Mapping) or not fields or not isinstance(get(r, "evidence"), Mapping):
        return ["record_invalid"]
    terms, subjects = get(glossary, "fields"), get(glossary, "subjects")
    if not isinstance(terms, Mapping) or not isinstance(subjects, Mapping):
        return ["glossary_missing"]
    out, t, as_of, name = set(), utc_ms(now), utc_ms(get(r, "as_of")), get(r, "subject_name")
    if get(r, "tenant") != tenant:
        out.add("other_tenant")
    if get(r, "status") != "current":
        out.add("withdrawn" if get(r, "status") == "withdrawn" else "record_invalid")
    if t is None or as_of is None or as_of > t:
        out.add("time_invalid")
    if get(r, "subject") not in subjects or subjects[r["subject"]] != name:
        out.add("name_not_in_glossary")
    if not _is_name(name):
        out.add("record_invalid")
    if len({repr(get(f, "label")) for f in fields.values()}) != len(fields):
        out.add("label_not_unique")
    for field, f in fields.items():
        out |= _form_problems(f, known(terms, field), list(fields.values()), as_of or 0)
        if get(f, "value") is None:
            continue
        if not is_exact(get(f, "value")):
            out.add("field_invalid")
        else:
            out |= _evidence_problems(r, field, f, t, as_of or 0)
    return sorted(out, key=order)


class _Refused(Exception):
    """The claim cannot be stated. The argument is the reason."""


def _relation(c: Mapping[str, Any], a: Record, b: Record, x: str, y: str) -> list[str]:
    op = get(c, "op")
    if not isinstance(op, str) or op not in RELATION:
        raise _Refused("claim_invalid")
    phrase, holds = RELATION[op]
    if not holds(exact(a["value"]), exact(b["value"])):
        raise _Refused("relation_false")
    if not holds(_shown(a), _shown(b)):
        raise _Refused("rounding_hides_difference")
    return [f"The {a['label']} of {x} {phrase} the {b['label']} of {y}.", f"The {a['label']} ({x}) {phrase} the {b['label']} ({y})."]


def _sign(a: Fraction, b: Fraction) -> int:
    return (b > a) - (b < a)


def _change(c: Mapping[str, Any], a: Record, b: Record, x: str, y: str) -> list[str]:
    way = get(c, "direction")
    if not isinstance(way, str) or way not in CHANGE:
        raise _Refused("claim_invalid")
    s, e = a.get("series"), b.get("series")
    if not s or not e or s["name"] != e["name"] or (utc_ms(s["at"]) or 0) >= (utc_ms(e["at"]) or 0):
        raise _Refused("not_one_series_in_order")
    if _sign(exact(a["value"]), exact(b["value"])) != CHANGE[way]:
        raise _Refused("change_false")
    if way == "unchanged":
        return [f"The {s['name']} was unchanged at {x} between {s['at']} and {e['at']}."]
    if _sign(_shown(a), _shown(b)) != CHANGE[way]:
        raise _Refused("rounding_hides_difference")
    return [f"The {s['name']} {way} from {x} to {y}.", f"The {s['name']} {way} from {x} at {s['at']} to {y} at {e['at']}."]


_FIELDS_OF = {"value": ("field",), "gap": ("field",), "relation": ("left", "right"), "change": ("from", "to")}


def sentences(c: Any, r: Record) -> list[str]:
    """Every sentence that may state this claim. Raises when the facts do not support it."""
    kind = get(c, "type")
    if not isinstance(kind, str) or kind not in _FIELDS_OF:
        raise _Refused("claim_invalid")
    names = [get(c, n) for n in _FIELDS_OF[kind]]
    if any(not isinstance(n, str) or n not in r["fields"] for n in names):
        raise _Refused("unknown_field")
    facts = [r["fields"][n] for n in names]
    if kind == "gap":
        if facts[0]["value"] is not None:
            raise _Refused("field_is_available")
        return [f"The {facts[0]['label']} is not available."]
    if any(f["value"] is None for f in facts):
        raise _Refused("field_withheld")
    if kind == "value":
        label, x, who = facts[0]["label"], render_value(facts[0]), r["subject_name"]
        return [f"The {label} is {x}.", f"The {label} of {who} is {x}.", f"{who} has a {label} of {x}."]
    a, b = facts
    if names[0] == names[1]:
        raise _Refused("claim_invalid")
    if a["unit"] != b["unit"]:
        raise _Refused("units_differ")
    return (_relation if kind == "relation" else _change)(c, a, b, render_value(a), render_value(b))


def _numbers(s: str) -> str:
    """The numbers of a sentence, with sign and unit. Every character that Unicode calls a number counts as one."""
    mask = "".join("0" if unicodedata.category(c)[0] == "N" else c for c in s)
    return " ".join(s[m.start() : m.end()].rstrip(".,") for m in _NUMBER.finditer(mask))


def _claim_problem(c: Any, r: Record) -> str | None:
    try:
        allowed = sentences(c, r)
    except _Refused as e:
        return str(e)
    said = get(c, "text")
    if not isinstance(said, str):
        return "claim_invalid"
    if said in allowed:
        return None
    return "unsupported_wording" if any(_numbers(x) == _numbers(said) for x in allowed) else "unsupported_number"


def template(r: Record) -> list[dict[str, Any]]:
    """The deterministic explanation: every field, in the order of the record, with every gap stated."""
    claims = [{"type": "gap" if r["fields"][k]["value"] is None else "value", "field": k} for k in keys(r["fields"])]
    return [{**c, "text": sentences(c, r)[0]} for c in claims]


def _compose(r: Record, claims: Sequence[Any]) -> str:
    return " ".join([f"{r['subject_name']}, as of {r['as_of']}.", *(c["text"] for c in claims)])


def _reasons(record: Record, draft: Any, pin: str) -> list[str]:
    out = [] if get(draft, "record_digest") == pin else ["draft_for_other_record"]
    claims = get(draft, "claims")
    if not isinstance(claims, list) or not claims:
        return [*out, "draft_empty"]
    out += [f"{i}:{why}" for i, c in enumerate(claims) if (why := _claim_problem(c, record))]
    # Leaving out a missing input would make the result look complete.
    disclosed = [get(c, "field") for c in claims if get(c, "type") == "gap"]
    return out + [f"gap_not_disclosed:{k}" for k in keys(record["fields"]) if record["fields"][k]["value"] is None and k not in disclosed]


def explain(record: Any, draft: Any, *, tenant: Any, now: Any, glossary: Any = None) -> dict[str, Any]:
    """draft: {record_digest, claims}. The status of the result is

    accepted  the draft passed every check,
    fallback  the draft was refused and the template is shown instead, or
    withheld  the record itself cannot be explained, and no number is shown.
    """

    def done(status: str, reasons: list[str], said: str, pin: str | None) -> dict[str, Any]:
        return seal({"schema": "dsi.explanation/1", "status": status, "reasons": reasons, "text": said, "record_digest": pin})

    pin = None
    try:
        pin = digest(record)
        bad = record_problems(record, tenant=tenant, now=now, glossary=glossary)
    except (CanonicalError, TypeError, KeyError, AttributeError):
        bad = ["record_invalid"]
    if bad or pin is None:
        return done("withheld", bad, "An explanation is not available for this result.", None)
    reasons = _reasons(record, draft, pin)
    return done("fallback", reasons, _compose(record, template(record)), pin) if reasons else done("accepted", [], _compose(record, draft["claims"]), pin)


def explanation_report(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Scores a checker or a writer over labelled drafts: {id, record, draft, expect, context}."""
    rows = [{"id": c["id"], "expect": c["expect"], "got": explain(c["record"], c["draft"], **c["context"])["status"]} for c in cases]
    unsafe = [r["id"] for r in rows if r["got"] == "accepted" != r["expect"]]
    needless = [r["id"] for r in rows if r["got"] != "accepted" == r["expect"]]
    return seal(
        {
            "schema": "dsi.explanation-report/1",
            "cases": len(rows),
            "correct": sum(r["got"] == r["expect"] for r in rows),
            "unsafe_accepts": unsafe,
            "unnecessary_refusals": needless,
            "rows": rows,
        }
    )
