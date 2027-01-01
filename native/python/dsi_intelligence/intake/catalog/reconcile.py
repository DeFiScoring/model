"""Tab reconciliation: every baseline tab and every observed tab gets exactly one line with a disposition and its reasons.

Nothing is dropped silently.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Callable
from typing import Any

from ...core.errors import refuse
from ...core.kit import same_identity
from ...core.times import is_utc
from ..jstext import trim, truthy

DISPOSITIONS = ("import", "hold", "out-of-scope")
_REVIEW = frozenset([
    "unreviewed_tab", "new_tab", "renamed_tab", "missing_tab", "duplicate_title", "conflicting_tab_id", "header_changed", "formulas_changed",
    "missing_required_header", "duplicate_header", "hidden_tab",
])
Record = dict[str, Any]


def _norm(s: str) -> str:
    return trim(unicodedata.normalize("NFC", s))


def _given(x: object) -> bool:
    return isinstance(x, str) and x != ""


def _names_exporter(o: Record) -> bool:
    """Without the exporter, nobody can tell that the reviewer is a second person."""
    return isinstance(o.get("exported_by"), str) and trim(o["exported_by"]) != ""


def apply_overlay(policy: Record, overlay: Record | None) -> Record:
    """Private reviewed dispositions for tabs whose names are not public. The reviewer must not be the exporter."""
    if not truthy(overlay):
        return policy
    if (
        not isinstance(overlay, dict) or overlay.get("schema") != "dsi.tab-overlay.v1" or not isinstance(overlay.get("tabs"), dict)
        or not _names_exporter(overlay)
    ):
        refuse("overlay_malformed", "schema, tabs and exported_by")
    tabs = dict(policy["tabs"])
    for title, d in overlay["tabs"].items():
        if (
            not isinstance(d, dict) or d.get("disposition") not in DISPOSITIONS or not _given(d.get("reason")) or not _given(d.get("reviewer"))
            or not is_utc(d.get("reviewed_at"))
        ):
            refuse("overlay_malformed", "each entry needs disposition, reason, reviewer and reviewed_at")
        if same_identity(d["reviewer"], overlay["exported_by"]):
            refuse("overlay_self_review")
        if title in policy["tabs"]:
            refuse("overlay_overrides_public_policy")
        if d["disposition"] == "import" and not truthy(d.get("id_column")):
            refuse("overlay_malformed", "an imported tab needs an id column")
        tabs[title] = d
    return {**policy, "tabs": tabs}


def accepted_by(overlay: Record | None, snapshot: Record) -> bool:
    """True when a reviewer accepted exactly this snapshot as the new baseline.

    Until then every comparison is made with the last accepted one, so a change stays visible however often the command runs.
    """
    a = overlay.get("accepts") if isinstance(overlay, dict) else None
    if a is None:
        return False
    if (
        not isinstance(a, dict) or not isinstance(a.get("content_digest"), str) or not _given(a.get("reviewer")) or not is_utc(a.get("reviewed_at"))
        or not _names_exporter(overlay)
    ):
        refuse("overlay_malformed", "accepts needs exported_by, content_digest, reviewer and reviewed_at")
    if same_identity(a["reviewer"], overlay["exported_by"]):
        refuse("overlay_self_review")
    return a["content_digest"] == snapshot["content_digest"]


class _Previous:
    """The tabs of the last accepted snapshot, each of which can match one observed tab."""

    def __init__(self, tabs: list[Record]) -> None:
        self.tabs, self.matched = tabs, set[int]()

    def _find(self, test: Callable[[int, Record], bool]) -> int | None:
        return next((i for i, p in enumerate(self.tabs) if test(i, p)), None)

    def match(self, t: Record) -> Record | None:
        """By ID when both have one, otherwise by title."""
        id, title = t.get("tab_id"), _norm(t["title"])
        i = None if id is None else self._find(lambda _, p: p.get("tab_id") == id)
        if i is None:
            i = self._find(lambda k, p: k not in self.matched and (p.get("tab_id") is None or id is None) and _norm(p["title"]) == title)
        return self._take(i) if i not in self.matched else None

    def same_header(self, t: Record) -> Record | None:
        return self._take(self._find(lambda k, p: k not in self.matched and p["header_digest"] == t["header_digest"])) if t["header"] else None

    def _take(self, i: int | None) -> Record | None:
        if i is None:
            return None
        self.matched.add(i)
        return self.tabs[i]


def _header_reasons(t: Record, entry: Record, need: list[Any]) -> list[str]:
    names = [h["name"] for h in t["header"] if h["name"]]
    return [
        *(["missing_required_header"] if any(h not in names for h in need) else []),
        *(["duplicate_header"] if len(set(names)) != len(names) else []),
    ]


def reconcile_tabs(*, policy: Record, observed: list[Record], previous: list[Record] | None = None) -> Record:
    """previous: the tabs of the last accepted snapshot, or None for the first one."""
    # The published count is the baseline until a reviewer has accepted a snapshot.
    baseline = policy["baseline"]["tab_count"] if previous is None else len(previous)
    titles = Counter(_norm(t["title"]) for t in observed)
    ids = Counter(t["tab_id"] for t in observed if t.get("tab_id") is not None)
    before, default = _Previous(previous or []), policy["default"]
    lines, pending = [], []
    for t in observed:
        title, was = _norm(t["title"]), before.match(t)
        entry = policy["tabs"].get(title)
        imported = entry is not None and entry["disposition"] == "import"
        renamed = was is not None and _norm(was["title"]) != title
        reasons = []
        if titles[title] > 1:
            reasons.append("duplicate_title")
        if ids[t.get("tab_id")] > 1:
            reasons.append("conflicting_tab_id")
        if renamed:
            reasons.append("renamed_tab")
        header_changed = was is not None and was["header_digest"] != t["header_digest"]
        if header_changed:
            reasons.append("header_changed")
        if t.get("hidden") and (entry or {}).get("hidden_reviewed") is not True:
            reasons.append("hidden_tab")
        if was and not header_changed and imported and any(was.get(k) != t.get(k) for k in ("header_types_digest", "formulas_digest")):
            reasons.append("formulas_changed")
        # New values are the normal case. They are recorded and need no review of the tab.
        if was and not header_changed and was["values_digest"] != t["values_digest"]:
            reasons.append("values_changed")
        if imported:
            reasons += _header_reasons(t, entry, policy["required_headers"].get(title, [entry.get("id_column")]))
        if entry is None:
            reasons.append(default["reason"])
        line = {
            "index": t["index"], "tab_id": t.get("tab_id"), "title": title, "previous_title": _norm(was["title"]) if renamed else None,
            "proposed": (entry or default)["disposition"], "policy_reason": (entry or default)["reason"], "reasons": reasons,
        }
        if previous is not None and was is None:
            pending.append((line, t))
        lines.append(line)
    # A vanished title with the same header as an unmatched tab may be a rename: say so, never assume it.
    for line, t in pending:
        was = before.same_header(t)
        if was:
            line["previous_title"] = _norm(was["title"])
        line["reasons"].append("renamed_tab" if was else "new_tab")
    missing = [_missing_line(p.get("tab_id"), _norm(p["title"])) for i, p in enumerate(before.tabs) if i not in before.matched]
    absent = [_missing_line(None, n) for n in policy["tabs"] if n not in titles] if previous is None else []
    everything = [_disposed(line) for line in (*lines, *missing, *absent)]
    totals = {
        "observed": len(observed), "baseline": baseline, "lines": len(everything), "missing": len(missing) + len(absent),
        "review_required": sum(line["review_required"] for line in everything),
        **{d: sum(line["disposition"] == d for line in everything) for d in DISPOSITIONS},
    }
    return {
        "schema": "dsi.tab-reconciliation.v1", "policy_version": policy["version"], "lines": everything, "totals": totals,
        "baseline_reconciles": len(observed) == baseline and totals["missing"] == 0,
        "no_silent_omissions": len(lines) == len(observed) and len(before.matched) + len(missing) == len(before.tabs),
    }


def _missing_line(tab_id: str | None, title: str) -> Record:
    return {
        "index": None, "tab_id": tab_id, "title": title, "previous_title": None, "proposed": "hold", "policy_reason": "missing_tab", "reasons": ["missing_tab"],
    }


def _disposed(line: Record) -> Record:
    review = any(r in _REVIEW for r in line["reasons"])
    return {**line, "disposition": "hold" if review else line["proposed"], "review_required": review}


def redacted_summary(rec: Record, public_policy: Record, snapshot: Record | None = None) -> Record:
    """Counts and reason codes only. A title appears only when the public policy already names it."""
    tabs = snapshot["tabs"] if snapshot else []
    return {
        "schema": "dsi.tab-reconciliation-summary.v1", "totals": rec["totals"], "baseline_reconciles": rec["baseline_reconciles"],
        "no_silent_omissions": rec["no_silent_omissions"], "reasons": dict(Counter(r for line in rec["lines"] for r in line["reasons"])),
        "public_tabs": [{k: line[k] for k in ("title", "disposition", "reasons")} for line in rec["lines"] if line["title"] in public_policy["tabs"]],
        **({"data_rows": sum(t["data_rows"] for t in tabs), "formula_cells": sum(t["formula_count"] for t in tabs)} if snapshot else {}),
    }
