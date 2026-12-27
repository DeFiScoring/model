"""Shared by the tests of the research catalogue."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import dsi_intelligence.intake.catalog as package
from dsi_intelligence.intake.catalog.snapshot import capture_workbook, source_key
from dsi_intelligence.intake.catalog.synthetic import synthetic_port

KEY = bytes([7]) * 32
OPTIONS = {"source_key": source_key(KEY, "synthetic-register"), "captured_at": "2026-01-04T00:00:00Z"}


def packaged(name: str) -> dict[str, Any]:
    return json.loads((Path(package.__file__).parent / name).read_text("utf-8"))


POLICY, REQUIRED = packaged("tab-policy.v1.json"), packaged("required-exports.v1.json")


def capture(tabs: list[dict[str, Any]], *, options: dict[str, Any] | None = None, **port: Any) -> dict[str, Any]:
    return asyncio.run(capture_workbook(synthetic_port(tabs, **port), **{**OPTIONS, **(options or {})}))


def observed(tabs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return capture(tabs)["snapshot"]["tabs"]


def line_of(report: dict[str, Any], title: str) -> dict[str, Any]:
    return next(line for line in report["lines"] if line["title"] == title)
