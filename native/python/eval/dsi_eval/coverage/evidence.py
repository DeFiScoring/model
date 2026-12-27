"""Checks the record of network evidence and shows it as a document.

    python3 -m dsi_eval.coverage evidence > ../../../docs/network-coverage/network-evidence.md

The record is research. It holds no combined score and cannot activate a source.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import loads
from ..core.errors import ROOT, fail
from .snapshot import RIGHTS

RECORD_FILE = ROOT / "evaluation" / "network-coverage" / "networks.v1.json"
DOCUMENT = ROOT / "docs" / "network-coverage" / "network-evidence.md"
LEVELS = ("high", "medium", "low", "none")
_TOP = {"schema", "as_of", "purpose", "activates_source", "combined_score", "core", "dimensions", "sources", "networks", "research_order"}
_SOURCE = {"url", "stated", "read", "rights"}
_EVIDENCE = {"finding", "confidence", "sources", "limitation"}
_RECOMMENDATION = {"question", "basis", "order", "next", "reason", "evidence", "confidence", "as_of", "rights"}
_DATE = re.compile(r"[0-9]{4}(?:-[0-9]{2}){0,2}")
_FIGURE = re.compile(r"[$€]|\d+(\.\d+)?\s?(%|billion|million|bn\b)", re.I)

Record = Mapping[str, Any]


def load_record() -> Any:
    return loads(RECORD_FILE.read_bytes())


def _need(ok: Any, code: str) -> None:
    if not ok:
        fail("usage", code)


def _keys(value: Any, wanted: set[str], code: str) -> None:
    _need(isinstance(value, Mapping) and set(value) == wanted, code)


def _is_date(value: Any) -> bool:
    return isinstance(value, str) and _DATE.fullmatch(value) is not None


def _check_source(source: Any, as_of: str) -> None:
    _keys(source, _SOURCE, "bad_source")
    read, stated = source["read"], source["stated"]
    _need(isinstance(source["url"], str) and source["url"].startswith("https://"), "bad_source")
    _need(_is_date(read) and read <= as_of and source["rights"] in RIGHTS, "bad_source")
    _need(stated is None or (_is_date(stated) and stated <= read), "bad_source")


def _check_evidence(record: Record, dimension: str, e: Any) -> None:
    _keys(e, _EVIDENCE, "bad_evidence")
    known = isinstance(e["sources"], list) and all(isinstance(s, str) and s in record["sources"] for s in e["sources"])
    text = isinstance(e["limitation"], str) and e["limitation"] and (e["finding"] is None or isinstance(e["finding"], str))
    _need(dimension in record["dimensions"] and e["confidence"] in LEVELS and text and known, "bad_evidence")
    empty = e["finding"] is None
    _need(empty == (e["confidence"] == "none") and empty == (not e["sources"]), "claim_needs_source")
    # Amounts from sources that restrict reuse stay out of this public file.
    if any(record["sources"][s]["rights"] == "restricted" for s in e["sources"]):
        _need(not _FIGURE.search(f"{e['finding']}{e['limitation']}"), "restricted_figure")


def _check_recommendation(record: Record, q: Any) -> None:
    _keys(q, _RECOMMENDATION, "bad_recommendation")
    _need(_is_date(q["as_of"]) and q["confidence"] in LEVELS[:3] and q["rights"] and q["evidence"], "bad_recommendation")
    for network in q["order"]:
        _need(any(place.startswith(f"{network}/") for place in q["evidence"]), "recommendation_without_evidence")
    # A recommendation is never surer than its weakest evidence.
    for place in q["evidence"]:
        network, _, dimension = place.partition("/")
        e = record["networks"].get(network, {}).get(dimension)
        _need(e and e["finding"] and LEVELS.index(q["confidence"]) >= LEVELS.index(e["confidence"]), "recommendation_overstated")


def check_evidence(record: Any) -> Any:
    _keys(record, _TOP, "bad_record")
    _need(record["schema"] == "dsi.network-evidence/1" and record["purpose"] == "research", "bad_record")
    _need(_is_date(record["as_of"]) and all(isinstance(record[k], Mapping) for k in ("sources", "networks")), "bad_record")
    _need(record["activates_source"] is False, "record_cannot_activate")
    _need(record["combined_score"] is None, "no_combined_score")
    for source in record["sources"].values():
        _check_source(source, record["as_of"])
    for name, dimensions in record["networks"].items():
        _need(name and isinstance(dimensions, Mapping), "bad_evidence")
        for dimension, e in dimensions.items():
            _check_evidence(record, dimension, e)
    used = {s for dimensions in record["networks"].values() for e in dimensions.values() for s in e["sources"]}
    _need(set(record["sources"]) <= used, "unused_source")
    for network in record["core"]:
        _need(set(record["dimensions"]) <= set(record["networks"].get(network, ())), "core_network_incomplete")
    for q in record["research_order"]:
        _check_recommendation(record, q)
    return record


_INTRO = (
    "This is research. It has no combined score, admits no network and activates no source. Figures from sources that restrict republication are left out.",
    "",
    "Confidence: **high** means that the project's own text was read, or a cited file was checked. **Medium** means a search summary of the page or a secondary record. **None** means no evidence.",
    "",
    "## Research order, one question at a time",
    "",
    "| Question | Basis | Order | Next | Confidence | Reason |",
    "|---|---|---|---|---|---|",
)


def _table_row(cells: Sequence[str]) -> str:
    return f"| {' | '.join(cells)} |"


def _dimension(record: Record, name: str) -> list[str]:
    title = name.replace("_", " ")
    lines = ["", f"## {title[0].upper()}{title[1:]}", "", "| Network | Finding | Confidence | Sources | Limitation |", "|---|---|---|---|---|"]
    for network, dimensions in record["networks"].items():
        if e := dimensions.get(name):
            links = ", ".join(f"[{s}]({record['sources'][s]['url']})" for s in e["sources"])
            lines.append(_table_row([network, "No evidence" if e["finding"] is None else e["finding"], e["confidence"], links or "none", e["limitation"]]))
    missing = [network for network, dimensions in record["networks"].items() if not dimensions.get(name)]
    return [*lines, "", f"Not examined: {', '.join(missing)}."] if missing else lines


def render(record: Record) -> str:
    link = "[`networks.v1.json`](../../evaluation/network-coverage/networks.v1.json)"
    lines = ["# Network evidence", "", f"Rendered from {link}. State of {record['as_of']}. Do not edit by hand.", "", *_INTRO]
    for q in record["research_order"]:
        lines.append(_table_row([q["question"], q["basis"], ", ".join(q["order"]), "none" if q["next"] is None else q["next"], q["confidence"], q["reason"]]))
    lines += ["", "The orders answer different questions and must not be merged into one ranking."]
    for name in record["dimensions"]:
        lines += _dimension(record, name)
    lines += ["", "## Sources", "", "| Source | Date stated | Date read | Rights |", "|---|---|---|---|"]
    for name, s in record["sources"].items():
        lines.append(_table_row([f"[{name}]({s['url']})", "undated" if s["stated"] is None else s["stated"], s["read"], s["rights"]]))
    return "\n".join([*lines, ""])
