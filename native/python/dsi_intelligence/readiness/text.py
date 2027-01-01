"""The report as plain lines for a terminal."""

from __future__ import annotations

from collections.abc import Iterator

from .inputs import Json


def _n(x: object, unit: str = "") -> str:
    return "unknown" if x is None else f"{x}{unit}"


def _of(x: Json | None) -> str:
    return "unknown" if x is None else f"{x['passed']} of {x['of']}"


def _row(r: Json) -> Iterator[str]:
    yield f"{r['specialist']}: {r['state']}{' (invented model)' if r['synthetic_model'] else ''}"
    if r["next"] is not None:
        yield f"  next   {r['next']['gate']}: {r['next']['reason']} (#{r['next']['issue']}). {r['next']['next']}"
    yield "  gates  " + ", ".join(f"{g['gate']} {g['state']}" for g in r["gates"])
    yield f"  tasks  {', '.join(r['tasks']) or 'none'}"
    if (t := r["trial"]) is not None:
        origin = "stand-in" if t["synthetic"] else "reported"
        yield f"  trial  {t['result']}, {origin}, {_n(t['age_days'])} days old, peak memory {_n(t['peak_bytes'], ' bytes')}"
        for x in t["loads"]:
            yield (f"         {x['at_once']} at once: p50 {_n(x['p50_ms'], ' ms')}, p95 {_n(x['p95_ms'], ' ms')}, answered {x['answered']} of {x['requests']}, "
                   f"right {x['structured_right']} of {x['structured_asked']}")
    if (e := r["evaluation"]) is not None:
        origin = "stand-in" if e["synthetic"] else "reported"
        yield f"  tested {e['result']}, {origin}, verdict {e['verdict']}, {e['cases']} cases, expires {_n(e['expires_at'])}"
        yield (f"         accepted {_of(e['accepted_answers'])}, refused when it should {_of(e['refused_when_it_should'])}, "
               f"answered when it could {_of(e['answered_when_it_could'])}")
        yield f"         cost for each accepted case {_n(e['cost']['usd_per_accepted_case'], ' USD')}, accepted cases {_n(e['cost']['accepted_cases'])}"


def render(r: Json) -> str:
    lines = [f"Readiness at {r['at']}", ""]
    if r.get("historical"):
        lines += ["Historical replay. The recorded gates describe the supplied snapshot.", ""]
    if not r["specialists"]:
        lines += ["No specialist and no model is known.", ""]
    for row in r["specialists"]:
        lines += [*_row(row), ""]
    bad = r["inputs"]
    lines += [f"Summaries refused: {', '.join(f'{k} {v}' for k, v in bad['refused'].items()) or 'none'}. Repeated: {bad['repeated']}. "
              f"Runs of other models: {bad['runs_of_other_models']}. Runs without a model: {bad['runs_without_a_model']}.", *r["notes"]]
    return "\n".join(lines) + "\n"
