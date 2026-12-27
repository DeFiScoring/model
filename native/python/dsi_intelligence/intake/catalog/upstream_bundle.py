"""Writes the tabs that the website contract covers as the CSV bundle that its importer reads. Displayed values only."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping
from typing import Any

from ...core.canonical import sha256
from ...core.errors import refuse
from ..jstext import trim
from ..parsers.csv import to_csv

Record = dict[str, Any]
_NOT_NAME = re.compile("[^a-z0-9]+")


def _table(rows: list[Record]) -> list[list[str]]:
    """The cells as full rows, at least as wide as the header."""
    width, table = rows[0]["cells"][-1]["c"], []
    for r in rows:
        line = [""] * max(width, r["cells"][-1]["c"])
        for c in r["cells"]:
            line[c["c"] - 1] = c["v"]
        table.append(line)
    return table


def to_upstream_bundle(
    *, reconciliation: Record, rows: Mapping[int, list[Record]], exported_at: str, exported_by: str, contract_tabs: Collection[str],
    register_id: str = "local-ai-intelligence-master-register", contract_version: int = 2,
) -> Record:
    """{manifest, manifestBytes, files: name -> bytes}"""
    if not reconciliation["no_silent_omissions"]:
        refuse("reconciliation_incomplete")
    files: dict[str, bytes] = {}
    sheets = []
    for line in reconciliation["lines"]:
        title = line["title"]
        if line["disposition"] != "import" or title not in contract_tabs:
            continue
        table = _table(rows[line["index"]])
        data, file = to_csv(table).encode(), f"{_NOT_NAME.sub('-', title.lower())}.csv"
        files[file] = data
        filled = sum(any(trim(v) for v in r) for r in table[1:])
        sheets.append({"name": title, "file": file, "sha256": sha256(data), "rows": filled, "bytes": len(data)})
    manifest = {
        "schema": "intel.register-export-manifest", "version": 1, "register_id": register_id, "method": "offline-export", "exported_at": exported_at,
        "exported_by": exported_by, "contract_version": contract_version, "sheets": sheets,
    }
    return {"manifest": manifest, "manifestBytes": json.dumps(manifest, indent=2, ensure_ascii=False).encode(), "files": files}
