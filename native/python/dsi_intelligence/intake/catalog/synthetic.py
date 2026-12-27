"""A synthetic 95-tab register. It contains no value from the real one."""

from __future__ import annotations

from typing import Any

Record = dict[str, Any]
CONTRACT_HEADERS: dict[str, list[str]] = {
    "Evidence Log": ["Entry ID", "Agent ID", "UTC date", "Claim / field", "Official URL", "Quote / locator", "Revision", "Result", "Rights / restrictions",
                     "Next action"],
    "Test Inventory": ["Test ID", "Source path", "Commit", "Suite", "Module", "Assertion", "Expected", "Verification", "Next action"],
    "Regression Library": ["Fixture ID", "Source", "Inputs", "Expected", "Oracle", "Failing commit", "Fixing commit", "Status"],
    "Verification Oracles": ["Oracle ID", "Algorithm", "Source revision", "Arithmetic profile", "Independent implementation", "Status"],
    "Research Gaps": ["Gap ID", "Capability", "Level", "Missing evidence", "Priority", "Owner role", "Status", "Next action"],
    "Agent Evaluations": ["Evaluation ID", "Model revision", "Task", "Configuration", "Result", "Evidence", "Status"],
}
_STATES = ("Proposed", "Verified", "Rejected", "Superseded")
_STATE_COLUMN = {"Evidence Log": "Result", "Test Inventory": "Verification"}


def _cells(r: int, values: list[Any]) -> Record:
    cells = []
    for c, v in enumerate(values, 1):
        if isinstance(v, dict):
            cells.append({"c": c, "v": v["v"], "f": v["f"], "t": "number"})
        elif v != "":
            cells.append({"c": c, "v": str(v), "f": None, "t": "number" if isinstance(v, int) else "text"})
    return {"r": r, "cells": cells}


def _value(title: str, header: str, column: int, row: int) -> str:
    if column == 0:
        return f"SYN-{''.join(w[0] for w in title.split(' '))}-{row + 1}"
    if header == _STATE_COLUMN.get(title, "Status"):
        return _STATES[row % 4]
    return "2026-01-02" if header == "UTC date" else f"synthetic {header} {row + 1}"


def synthetic_register(*, tabs: int = 95, rows_per_tab: int = 4) -> list[Record]:
    out = [
        (title, [header, *([_value(title, h, c, i) for c, h in enumerate(header)] for i in range(rows_per_tab))])
        for title, header in CONTRACT_HEADERS.items()
    ]
    out.append(("Coverage Intelligence", [["Run reference", "Commit", "File"]]))
    out += [
        (f"Synthetic Tab {i:02d}", [["Ref", f"Field {i}", "Total"], [f"SYN-{i}-1", f"value {i}", {"v": "3", "f": "1+2"}]])
        for i in range(len(out) + 1, tabs + 1)
    ]
    return [
        {"tab_id": f"g{1000 + i}", "title": title, "index": i, "hidden": False, "rows": [_cells(r, values) for r, values in enumerate(rows, 1)]}
        for i, (title, rows) in enumerate(out)
    ]


class _SyntheticPort:
    def __init__(self, tabs: list[Record], revision: str, page_size: int, drop_page: bool, edit_during_read: bool, truncate_tab: str | None) -> None:
        self._tabs, self._revision, self._size = tabs, revision, page_size
        self._drop, self._edit, self._truncate, self._reads = drop_page, edit_during_read, truncate_tab, 0

    async def revision(self) -> str:
        return self._revision

    async def modified_at(self) -> str:
        return "2026-01-03T00:00:00Z"

    async def tab_count(self) -> int:
        return len(self._tabs)

    async def list_tabs(self, token: str | None) -> Record:
        start = int(token or 0)
        end = start + self._size
        page = [{k: v for k, v in t.items() if k != "rows"} for t in self._tabs[start:end]]
        return {"tabs": page, "next": str(end) if end < len(self._tabs) and not (self._drop and start > 0) else None}

    async def read_tab(self, tab_id: str) -> Record:
        self._reads += 1
        if self._edit and self._reads == 10:
            self._revision = "rev_2"
        tab = next(t for t in self._tabs if (t["title"] if t["tab_id"] is None else t["tab_id"]) == tab_id)
        return {"rows": tab["rows"], "complete": tab_id != self._truncate}


def synthetic_port(
    tabs: list[Record], *, revision: str = "rev_1", page_size: int = 40, drop_page: bool = False, edit_during_read: bool = False,
    truncate_tab: str | None = None,
) -> _SyntheticPort:
    """Workbook port over synthetic tabs. The options inject the faults that a capture has to notice."""
    return _SyntheticPort(tabs, revision, page_size, drop_page, edit_during_read, truncate_tab)
