"""Frozen replay of one model version.

The manifest pins everything that a result depends on. `replay()` refuses when a pinned artifact is absent or
different, and otherwise gives a sealed report whose digest depends on the manifest and the artifacts alone. It has
no clock, network or registry.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any

from ..core.canonical import CanonicalError, digest, is_digest, order, seal, sealed, sha256
from ..core.times import utc_ms
from .compare import compare_all, metric_rule_problems
from .point_in_time import field_rule_problems, reconstruct
from .table_model import model_fields, model_problems
from .values import MISSING, digest_or_none, get, keys, known

MANIFEST_KEYS = ("schema", "model", "artifacts", "cohort_rule", "as_of", "known_by", "fields", "metrics", "rounding", "overrides", "assumptions", "digest")
Calculation = Callable[[Any, dict[str, Any]], Any]  # (model, {inputs, gaps}) -> result


def build_manifest(body: Mapping[str, Any]) -> dict[str, Any]:
    return seal({"schema": "dsi.replay-manifest/1", **body})


def _interval_problems(m: Mapping[str, Any]) -> list[str]:
    at, by, start, end = utc_ms(m["as_of"]), utc_ms(m["known_by"]), utc_ms(get(m, "model", "effective_from")), get(m, "model", "effective_to")
    if at is None or by is None:
        return ["cutoff_invalid"]
    out = ["known_by_before_as_of"] if by < at else []
    # A version cannot have produced a result outside its own interval.
    if (start is not None and start > at) or (known(m, "model", "effective_to") and (utc_ms(end) or 0) <= at):
        out.append("model_version_not_in_force")
    return out


def _override_problems(m: Mapping[str, Any]) -> list[str]:
    rows = m["overrides"]
    if not isinstance(rows, list) or any(not all(known(o, k) for k in ("entity", "metric", "reason", "authority")) or get(o, "value") is MISSING for o in rows):
        return ["override_unexplained"]
    return [f"override_for_unknown_metric:{o['metric']}" for o in rows if get(m["metrics"], o["metric"]) is MISSING]


def manifest_problems(m: Any) -> list[str]:
    if not isinstance(m, Mapping):
        return ["manifest_missing"]
    out = [f"manifest_field_missing:{k}" for k in MANIFEST_KEYS if k not in m] + [f"manifest_field_unknown:{k}" for k in keys(m) if k not in MANIFEST_KEYS]
    if out:
        return out
    if m["schema"] != "dsi.replay-manifest/1":
        out.append("manifest_schema")
    if not sealed(m):
        out.append("manifest_digest_mismatch")
    if not known(m, "model", "id") or not is_digest(get(m, "model", "code_digest")) or not is_digest(get(m, "model", "params_digest")):
        out.append("model_not_pinned")
    end = get(m, "model", "effective_to")
    if utc_ms(get(m, "model", "effective_from")) is None or (end is not None and utc_ms(end) is None):
        out.append("model_interval_invalid")
    out += [f"artifact_not_pinned:{k}" for k in ("observations", "cohort") if not is_digest(get(m, "artifacts", k))]
    out += _interval_problems(m)
    fields = m["fields"]
    if not isinstance(fields, Mapping) or not fields or any(not known(f, "unit") for f in fields.values()):
        out.append("units_undeclared")
    else:
        out += field_rule_problems(fields)
    out += metric_rule_problems(m["metrics"])
    if not m["rounding"]:
        out.append("rounding_undeclared")
    out += _override_problems(m)
    if not isinstance(m["assumptions"], list) or not m["assumptions"]:
        out.append("assumptions_undeclared")
    return out


def _changed(value: Any, want: str) -> bool:
    try:
        return digest(value) != want
    except CanonicalError:
        return True


def _model_blocks(model: Any, manifest: Mapping[str, Any]) -> list[str]:
    out = []
    if get(model, "id") != manifest["model"]["id"]:
        out.append("artifact_for_other_model")
    if get(model, "rounding") != manifest["rounding"]:
        out.append("rounding_differs_from_model")
    if known(model, "pillars"):
        bad = model_problems(model)
        undeclared = [] if bad else [f for f in dict.fromkeys(model_fields(model)) if f not in manifest["fields"]]
        out += [f"model_invalid:{x}" for x in bad] + [f"model_field_undeclared:{f}" for f in undeclared]
    return out


def _artifact_blocks(manifest: Mapping[str, Any], artifacts: Any) -> list[str]:
    pins = (("observations", manifest["artifacts"]["observations"]), ("cohort", manifest["artifacts"]["cohort"]), ("model", manifest["model"]["params_digest"]))
    out = []
    for name, want in pins:
        value = get(artifacts, name)
        if value is MISSING:
            out.append(f"artifact_missing:{name}")
        elif _changed(value, want):
            out.append(f"artifact_changed:{name}")
    code = get(artifacts, "code")
    if not isinstance(code, str):
        out.append("artifact_missing:code")
    elif sha256(code) != manifest["model"]["code_digest"]:
        out.append("artifact_changed:code")
    return out + (_model_blocks(artifacts["model"], manifest) if known(artifacts, "model") else [])


def _result_valid(r: Any) -> bool:
    """A score and a grade exist exactly when the state says so."""
    score, state = get(r, "score"), get(r, "state")
    return (score is None) == (get(r, "grade") is None) and state in (("withheld", "unscored") if score is None else ("rated", "scored"))


def _undeclared(results: Mapping[str, Any], references: Mapping[str, Any], metrics: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """A value that both sides give but no rule covers must be equal. One that only one side gives is named."""
    differ, single = [], set()
    for e, result in results.items():
        a, b = (x if isinstance(x, Mapping) else {} for x in (result, references[e]))
        differ += [f"undeclared_difference:{e}:{k}" for k in a if k in b and k not in metrics and digest(a[k]) != digest(b[k])]
        single |= {k for k in {*a} ^ {*b} if k not in metrics}
    return differ, sorted(single, key=order)


def _hindsight(manifest: Mapping[str, Any], rebuild: Callable[[str], dict[str, Any]], now: Mapping[str, Any]) -> list[str]:
    """What the result owes to information that arrived after `as_of`: members, inputs and gaps that differ from a rebuild with what was known then."""
    if (utc_ms(manifest["known_by"]) or 0) <= (utc_ms(manifest["as_of"]) or 0):
        return []
    then = rebuild(manifest["as_of"])["entities"]
    if then is None:
        return ["not_rebuilt"]
    out = []
    for e in sorted({*now, *then}, key=order):
        if e not in now or e not in then:
            out.append(f"member:{e}")
            continue
        out += [
            f"{e}.{f}"
            for f in sorted(manifest["fields"], key=order)
            if any(digest_or_none(get(now[e], k, f)) != digest_or_none(get(then[e], k, f)) for k in ("inputs", "gaps", "provenance"))
        ]
    return out


def _done(manifest: Any, blocked: list[str], **extra: Any) -> dict[str, Any]:
    head = {"schema": "dsi.replay-report/1", "manifest_digest": known(manifest, "digest"), "model": known(manifest, "model", "id")}
    return seal({**head, "status": "blocked" if blocked else "reproduced", "blocked": blocked, **extra})


def replay(manifest: Any, artifacts: Any, *, run: Calculation | None = None, reference: Calculation | None = None) -> dict[str, Any]:
    """`run` is the system under test and `reference` the independent calculation.

    artifacts: {code, model, observations, cohort}. `code` is the source text that `run` was loaded from. Its bytes
    must match the pin, but a function cannot prove where it came from, so loading it from that text is the duty of
    the caller.
    """
    blocked = manifest_problems(manifest)
    if blocked:
        return _done(manifest, blocked)
    blocked = _artifact_blocks(manifest, artifacts)
    if not callable(run) or not callable(reference):
        blocked.append("reference_missing")
    elif run is reference:
        blocked.append("reference_not_independent")
    if blocked or run is None or reference is None:
        return _done(manifest, blocked)

    def rebuild(known_by: str) -> dict[str, Any]:
        return reconstruct(observations=artifacts["observations"], cohort=artifacts["cohort"], fields=manifest["fields"], as_of=manifest["as_of"], known_by=known_by)

    snap = rebuild(manifest["known_by"])
    if not snap["ok"]:
        return _done(manifest, [f"observation:{x}" for x in snap["problems"]])
    if not snap["entities"]:
        return _done(manifest, ["empty_cohort"])
    return _judged(manifest, artifacts, snap["entities"], run, reference, rebuild)


def _judged(manifest: Any, artifacts: Any, entities: dict[str, Any], run: Calculation, reference: Calculation, rebuild: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    results, references, wrong = {}, {}, []
    for e, seen in entities.items():
        ask = [deepcopy([artifacts["model"], {"inputs": seen["inputs"], "gaps": seen["gaps"]}]) for _ in range(2)]  # neither side can change what the other reads
        results[e], references[e] = run(*ask[0]), reference(*ask[1])
        wrong += [f"{side}_from_other_model:{e}" for side, r in (("result", results[e]), ("reference", references[e])) if get(r, "model") != manifest["model"]["id"]]
        wrong += [] if _result_valid(results[e]) else [f"result_invalid:{e}"]
    compared, mismatches = compare_all(manifest["metrics"], results, references)
    differ, unreferenced = _undeclared(results, references, manifest["metrics"])
    # Overrides are shown beside the calculated value. They never replace it and never hide a mismatch.
    overrides = [{**o, "calculated": known(results, o["entity"], o["metric"])} for o in manifest["overrides"]]
    blocked = wrong + differ + [f"mismatch:{m['entity']}:{'null' if m['metric'] is None else m['metric']}:{m['why']}" for m in mismatches]
    blocked += [f"override_for_unknown_entity:{o['entity']}" for o in overrides if o["entity"] not in results]
    with_gaps = [e for e in entities if entities[e]["gaps"]]
    counts = {"entities": len(entities), "compared": compared, "mismatches": len(mismatches), "withheld": sum(known(r, "score") is None for r in results.values())}
    return _done(
        manifest,
        sorted(blocked, key=order),
        counts=counts | {"with_unchecked": sum(bool(known(r, "unchecked")) for r in results.values()), "with_gaps": len(with_gaps)},
        results=results,
        provenance={e: entities[e]["provenance"] for e in entities},
        gaps={e: entities[e]["gaps"] for e in with_gaps},
        hindsight=_hindsight(manifest, rebuild, entities),
        unreferenced=unreferenced,
        not_eligible=sorted((m["entity"] for m in artifacts["cohort"]["members"] if m["entity"] not in entities), key=order),
        mismatches=mismatches,
        overrides=overrides,
        assumptions=manifest["assumptions"],
    )


def manifest_diff(a: Any, b: Any, path: str = "") -> list[str]:
    """What changed between two manifests, so an altered assumption is visible."""
    if digest_or_none(a) == digest_or_none(b):
        return []
    if isinstance(a, list) and isinstance(b, list):
        a, b = ({str(i): v for i, v in enumerate(x)} for x in (a, b))
    if not isinstance(a, Mapping) or not isinstance(b, Mapping):
        return [path]
    names = [k for k in sorted({*a, *b}, key=order) if path or k != "digest"]
    return [x for k in names for x in manifest_diff(a.get(k, MISSING), b.get(k, MISSING), f"{path}.{k}" if path else k)]
