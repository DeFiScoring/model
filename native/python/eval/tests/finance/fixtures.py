"""An invented scoring model and invented observations. Not a DeFi Scoring model."""

import re
from copy import deepcopy
from itertools import count

from dsi_eval.core.canonical import digest, sha256
from dsi_eval.finance.replay import build_manifest

MODEL = {
    "id": "synthetic-credit@1.0.0",
    "scale": {"min": "300", "max": "850"},
    "rounding": "half_up",
    "pillars": [
        {
            "id": "collateral",
            "field": "health_factor",
            "weight": "0.6",
            "steps": [{"op": "lt", "at": "1", "value": "0"}, {"op": "lt", "at": "1.5", "value": "45"}],
            "otherwise": "95",
            "on_gap": {"action": "withhold"},
        },
        {
            "id": "size",
            "field": "value_usd",
            "weight": "0.4",
            "steps": [{"op": "gte", "at": "10000", "value": "90"}, {"op": "gte", "at": "250", "value": "55"}],
            "otherwise": "15",
            "on_gap": {"action": "neutral", "value": "50"},
        },
    ],
    "adjustments": [
        {"id": "very_safe", "field": "health_factor", "op": "gt", "at": "2", "delta": "50", "on_gap": "skip"},
        {"id": "concentrated", "field": "top_share", "op": "gt", "at": "0.8", "delta": "-40", "on_gap": "skip"},
    ],
    "bands": [{"key": "A", "floor": "735"}, {"key": "B", "floor": "647"}, {"key": "C", "floor": "300"}],
}
CODE = "synthetic source text of the scoring function"
UNITS = {"health_factor": "0.0001", "value_usd": "0.01", "top_share": "0.001"}
FIELDS = {"health_factor": {"unit": "ratio", "max_age_s": 86400}, "value_usd": {"unit": "USD"}, "top_share": {"unit": "ratio"}}
METRICS = {"score": {"kind": "score"}, "grade": {"kind": "grade"}, "state": {"kind": "state"}, "coverage": {"kind": "ratio", "unit": "ratio", "abs": "0", "rel": "0"}}


def _units(value, places):
    """A decimal text or n/d as a whole number of 10**-places."""
    if m := re.fullmatch(r"(\d+)/(\d+)", str(value)):
        whole, rest = divmod(int(m[1]) * 10**places, int(m[2]))
        assert rest == 0, "precision"
        return whole
    whole, _, fraction = str(value).partition(".")
    assert len(fraction) <= places, "precision"
    return int(whole + fraction.ljust(places, "0"))


def reference(_, case):
    """A second calculation in integers, written without the table engine."""
    inputs, name = case["inputs"], "synthetic-credit@1.0.0"
    usd = _units(inputs["value_usd"], 2) if "value_usd" in inputs else None
    if "health_factor" not in inputs:
        return {"model": name, "state": "withheld", "score": None, "grade": None, "coverage": "0" if usd is None else "2/5"}
    hf, top = _units(inputs["health_factor"], 6), _units(inputs.get("top_share", "0"), 6)
    a = 0 if hf < 1_000_000 else 45 if hf < 1_500_000 else 95
    b = 50 if usd is None else 90 if usd >= 1_000_000 else 55 if usd >= 25_000 else 15
    s = (300_000 + (6 * a + 4 * b) * 550 + 500) // 1000  # 300 + (6a + 4b) / 1000 * 550, rounded half up
    s += (50 if hf > 2_000_000 else 0) - (40 if top > 800_000 else 0)
    s = min(850, max(300, s))
    return {"model": name, "state": "rated", "score": str(s), "grade": "A" if s >= 735 else "B" if s >= 647 else "C", "coverage": "3/5" if usd is None else "1"}


_numbers = count(1)


def obs(entity, field, value, **change):
    row = {"id": f"o{next(_numbers)}", "entity": entity, "field": field, "value": value, "unit": FIELDS[field]["unit"]}
    return row | {"as_of": "2026-03-01T00:00:00Z", "known_at": "2026-03-01T00:05:00Z", "source": "synthetic", "revision": 0} | change


def member(entity, start="2025-01-01T00:00:00Z", end=None):
    return {"entity": entity, "eligible_from": start, "listing_known_at": start, "delisted_at": end, "delisting_known_at": end}


COHORT = {"members": [member("alpha"), member("beta", end="2026-03-10T00:00:00Z"), member("gone", end="2026-02-01T00:00:00Z"), member("later", "2026-04-01T00:00:00Z")]}


def observations():
    return [
        obs("alpha", "health_factor", "2.1"),
        obs("alpha", "value_usd", "12000.50"),
        obs("alpha", "top_share", "0.8"),
        obs("beta", "health_factor", "1.2"),
        obs("beta", "value_usd", "249.99"),
    ]


def setup(rows=None, **manifest):
    """(manifest, artifacts) that belong together. Keywords replace fields of the manifest."""
    rows = observations() if rows is None else rows
    artifacts = {"code": CODE, "model": deepcopy(MODEL), "observations": rows, "cohort": deepcopy(COHORT)}
    model = {"id": MODEL["id"], "code_digest": sha256(CODE), "params_digest": digest(artifacts["model"]), "effective_from": "2026-01-01T00:00:00Z", "effective_to": None}
    body = {"model": model, "artifacts": {"observations": digest(rows), "cohort": digest(artifacts["cohort"])}, "cohort_rule": "listed at the cutoff"}
    body |= {
        "as_of": "2026-03-01T12:00:00Z",
        "known_by": "2026-03-01T12:00:00Z",
        "fields": FIELDS,
        "metrics": METRICS,
        "rounding": "half_up",
        "overrides": [],
        "assumptions": ["synthetic data"],
    }
    return build_manifest(deepcopy(body | manifest)), artifacts


def repin(manifest, artifacts):
    """The manifest for artifacts that a test changed."""
    pins = {"observations": digest(artifacts["observations"]), "cohort": digest(artifacts["cohort"])}
    return build_manifest(manifest | {"artifacts": pins, "model": manifest["model"] | {"params_digest": digest(artifacts["model"])}})
