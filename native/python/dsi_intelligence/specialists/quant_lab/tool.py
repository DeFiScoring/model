"""Gives finished experiments to the forecasting specialist, in the form of a tool receipt. It computes nothing new."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ...core.canonical import digest, sha256
from ...core.errors import fail
from ..profiles.tools import RECEIPT, DomainTools

Json = dict[str, Any]
METHOD, FACTOR = "lab.experiment.summary", "lab.factor.summary"


def build_digest() -> str:
    """Digest of the code of this package. A result names the code that made it."""
    return digest({p.name: sha256(p.read_bytes()) for p in sorted(Path(__file__).parent.glob("*.py"))})


def _text(v: float | None) -> str | None:
    return None if v is None else f"{v:.6f}"


def summary(experiment: Mapping[str, Any], model: str) -> tuple[Json, Json]:
    """(output, units). The unit says "research estimate", so no figure stands alone as a fact."""
    r = experiment["models"].get(model)
    historic = experiment["schema"] == "dsi.lab-experiment.v1"
    gain_key = "gain_over_best_baseline" if historic else "gain_over_reference"
    if r is None or r[gain_key] is None:
        fail("usage", "no_candidate_with_this_name")
    measure, gain = experiment["measure"], r[gain_key]
    best = experiment["best_baseline" if historic else "reference_baseline"]
    figures = {
        "candidate_error": _text(r[measure]), "baseline_error": _text(experiment["models"][best][measure]),
        "gain": _text(gain["mean"]), "gain_low": _text(gain["low"]), "gain_high": _text(gain["high"])}
    output = {"experiment": experiment["family"], "candidate": model, "baseline": best, "measure": measure, "verdict": r["verdict"],
              "baseline_policy": "historical_test_selected" if historic else "fixed_by_label_kind",
              "survivorship": experiment["survivorship"]["status"], **figures}
    return output, {k: "(research estimate)" for k, v in figures.items() if v is not None}


def factor_summary(result: Mapping[str, Any], factor: str) -> tuple[Json, Json]:
    """(output, units) of one factor. How many were tried comes with it, because a finding means less after many tries."""
    f = result["factors"].get(factor)
    if f is None:
        fail("usage", "no_factor_with_this_name")
    figures = {"mean_relation": None, "relation_low": None, "relation_high": None, "corrected_chance": None, "beyond_the_last_outcome": None}
    if "mean" in f:
        low, high = f["interval"]["low"], f["interval"]["high"]
        figures = dict(zip(figures, map(_text, (f["mean"], low, high, f["corrected_chance"], f["beyond_the_last_outcome"])), strict=True))
    lost = f.get("fewer_entities", {}).get("lost_at")
    said = {"study": result["id"], "factor": factor, "verdict": f["verdict"], "dates": f["dates"], "factors_tried": result["tests"], "lost_at_entities": lost}
    output = said | figures
    return output, {k: "(research estimate)" for k, v in figures.items() if v is not None}


def lab_tool(experiments: Sequence[Mapping[str, Any]]) -> DomainTools:
    """call(request) for run_specialist(). The request names one experiment or study by its digest, and one model or factor."""
    by = {e["digest"]: e for e in experiments}
    kinds = {METHOD: {"dsi.lab-experiment.v1", "dsi.lab-experiment.v2"}, FACTOR: {"dsi.lab-factor-result.v1"}}

    def call(request: Json) -> Json:
        if request["method"] not in kinds:
            fail("usage", "method_of_another_tool")
        e = by.get(request["inputs"].get("experiment"))
        if e is not None and digest({k: v for k, v in e.items() if k != "digest"}) != e["digest"]:
            fail("drift", "experiment_altered")
        if e is not None and e["schema"] not in kinds[request["method"]]:
            e = None
        output, units = None, {}
        if e is not None:
            shown, key = (summary, "model") if request["method"] == METHOD else (factor_summary, "factor")
            output, units = shown(e, str(request["inputs"].get(key)))
        # Without a cohort nobody knows who is missing, so the figures are not the whole answer.
        checked = e is None or e["survivorship"]["status"] == "checked"
        status, reason = ("unknown", "experiment_not_found") if output is None else ("ok", None) if checked else ("partial", "survivorship_unchecked")
        return {
            "schema": RECEIPT, "method": request["method"], "engine": {"name": "quant-lab", "version": "1", "build_digest": build_digest()},
            "request_digest": digest(request), "status": status, "reason": reason,
            "output": output, "units": units,
            "notes": [], "basis": "observed", "origin": None, "output_digest": digest(output) if output else None, "synthetic": e is None or e["synthetic"],
        }

    return call
