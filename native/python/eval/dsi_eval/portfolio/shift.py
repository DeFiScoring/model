"""Has the input, or the result, of a qualified system moved since it was qualified? Unknown counts as moved.

`runner.report.drift` compares two runs on the same cases. This file is for later data, where the cases differ.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from typing import Any

from ..core.canonical import seal
from ..core.stats import wilson
from ..protocol.values import decimals, is_number

Json = dict[str, Any]
MIN_ROWS = 100
#: Usual limits for the stability index. They are conventions and no test.
WATCH, MOVED = 0.1, 0.25


def _shares(values: Sequence[Any], cuts: Sequence[float] | None, labels: Sequence[str]) -> list[float]:
    if cuts is None:
        seen = Counter(values)
        counts = [seen[k] for k in labels]
    else:
        counts = [0] * (len(cuts) + 1)
        for v in values:
            counts[sum(v > c for c in cuts)] += 1
    # Half a row for each part, so that an empty part does not give an endless index.
    return [(c + 0.5) / (len(values) + 0.5 * len(counts)) for c in counts]


def stability_index(before: Sequence[Any], after: Sequence[Any], parts: int = 10) -> float:
    """Population stability index. Numbers are cut at the quantiles of `before`, texts are counted. New texts are a part of their own."""
    if all(map(is_number, (*before, *after))):
        ordered = sorted(before)
        cuts = sorted({ordered[math.ceil(len(ordered) * i / parts) - 1] for i in range(1, parts)})
        a, b = (_shares(x, cuts, ()) for x in (before, after))
    elif all(isinstance(v, str) for v in (*before, *after)):
        labels = sorted(set(before) | set(after))
        a, b = (_shares(x, None, labels) for x in (before, after))
    else:
        raise TypeError("one kind of value is needed")
    return math.fsum((y - x) * math.log(y / x) for x, y in zip(a, b, strict=True))


def feature_shift(before: Sequence[Any], after: Sequence[Any]) -> Json:
    """A missing value is a value: a source that stops answering is a change."""
    gone_before, gone_after = (sum(v is None for v in x) for x in (before, after))
    old, new = ([v for v in x if v is not None] for x in (before, after))
    if min(len(old), len(new)) < MIN_ROWS:
        return {"status": "undersized", "index": None, "missing": [gone_before, gone_after]}
    index = stability_index(old, new)
    lost, kept = wilson(gone_after, len(after)), wilson(gone_before, len(before))
    more_missing = lost is not None and kept is not None and lost[0] > kept[1]
    status = "moved" if index >= MOVED or more_missing else "watch" if index >= WATCH else "no_shift_shown"
    return {"status": status, "index": decimals(index, 4), "missing": [gone_before, gone_after]}


def result_shift(qualified: tuple[int, int], later: tuple[int, int], *, target: float) -> Json:
    """(families passed, families) at the qualification and later. The later rate has to hold the target by itself."""
    then, now = wilson(*qualified), wilson(*later)
    if then is None or now is None:
        return {"status": "unknown", "ci95": None}
    status = "below_target" if now[1] < target else "fell" if now[1] < then[0] else "target_not_shown" if now[0] < target else "holds"
    return {"status": status, "ci95": [decimals(x, 4) for x in now]}


def review_needed(features: dict[str, Json], result: Json) -> Json:
    """Which findings end the use of a qualification until somebody looked. It never restores one."""
    reasons = [f"feature_{f['status']}:{name}" for name, f in sorted(features.items()) if f["status"] != "no_shift_shown"]
    suspend = result["status"] != "holds" or any(f["status"] in ("moved", "undersized") for f in features.values()) or not features
    if result["status"] != "holds":
        reasons.append(f"result_{result['status']}")
    if not features:
        reasons.append("no_feature_observed")
    return seal({"schema": "dsi.portfolio-shift/1", "status": "suspend" if suspend else "watch" if reasons else "keep", "reasons": reasons, "features": features, "result": result})
