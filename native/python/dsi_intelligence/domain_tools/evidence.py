"""Turns calculations into passages that a specialist can cite.

The model reads the figures as text, and the assistant withholds a claim with a figure that is not in a cited passage. So a
model can explain a calculated number and cannot add one.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from ..core.canonical import digest, sha256
from ..core.contracts import assert_contract
from ..core.errors import fail
from .client import TOOL, Calculation

Json = dict[str, Any]
#: Longest passage. A larger result has to be asked for in parts, because a cut one would look whole.
MAX_TEXT = 12_000


def _leaves(at: str, v: Any) -> Iterator[str]:
    if isinstance(v, dict) and v:
        for k, x in v.items():
            yield from _leaves(f"{at}.{k}" if at else k, x)
    elif isinstance(v, list) and v:
        for i, x in enumerate(v):
            yield from _leaves(f"{at}[{i}]", x)
    else:
        said = {None: "not known", True: "yes", False: "no"}.get(v) if v is None or isinstance(v, bool) else ("none" if v in ({}, []) else str(v))
        yield f"{at} = {said}"


def passage(c: Calculation) -> str:
    """The result with everything that is needed to read it: what was asked, for when, in which units and under which assumptions."""
    r, m = c.receipt, c.receipt["method"]
    head = [
        f"Calculation {m['id']} version {m['version']}, as of {r['as_of']}" + (f", chain {r['chain_id']}" if r["chain_id"] else ""),
        f"Units: {m['units']}" + (f" ({r['numeraire']})" if r["numeraire"] else ""), f"Rounding: {m['rounding']}",
        "Basis: a scenario with assumed inputs" if c.is_scenario else "Basis: observed inputs", *(f"Assumption: {a}" for a in m["assumptions"]),
        f"State: {c.state}" + (f" ({c.reason})" if c.reason else ""),
    ]
    if deployment := r.get("binding", {}).get("deployment"):
        block = deployment["block"]
        head.insert(1, f"Deployment {deployment['id']} on {deployment['chain_id']} at block {block['position']} ({block['hash']})")
    text = "\n".join([*head, *_leaves("", c.result)]) + "\n"
    return text if len(text) <= MAX_TEXT else fail("refused", "result_too_large_to_cite")


def evidence_item(c: Calculation, *, classification: str, produced_at: str, inputs_admitted: bool) -> Json:
    """{evidence, text, proposal}, the form of an item of the assistant. An abstention has no number, so there is nothing to cite.

    inputs_admitted: the host says that all evidence behind the input was admitted. Without that the item stays a candidate, and the
    assistant refuses candidates. A calculation never admits its own input.
    """
    if c.state == "abstained":
        fail("refused", "nothing_calculated", c.reason or "")
    text = passage(c)
    citation = assert_contract("citation", {
        "schema": "dsi.citation.v1", "kind": "document", "source_id": f"calculation.{c.receipt_digest[:16]}", "revision": c.receipt["revision"],
        "object_digest": c.receipt_digest, "text_digest": sha256(text), "locator": {"start_char": 0, "end_char": len(text)},
    })
    evidence = assert_contract("evidence", {
        "schema": "dsi.evidence.v1", "id": f"evidence.{digest(citation)[:16]}", "kind": "computation", "trust": "deterministic",
        "admission": "admitted" if inputs_admitted else "candidate", "classification": classification, "summary": text.partition("\n")[0],
        "content_digest": sha256(text), "citations": [citation],
        "produced_by": {"id": TOOL, "role": "financial-mathematician", "kind": "tool"}, "produced_at": produced_at, "parents": [],
    })
    return {"evidence": evidence, "text": text, "proposal": None}


class CalculationSource:
    """Evidence port of the assistant over calculations. It finds nothing else, and it checks a citation byte for byte."""

    def __init__(self, items: Sequence[Json]) -> None:
        self._items, self._by = list(items), {digest(x["evidence"]["citations"]): x for x in items}

    async def search(self, **_: Any) -> Json:
        return {"items": self._items, "gaps": [] if self._items else ["no_computed_result"]}

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        x = self._by.get(digest([citation]))
        if x is None:
            return "citation_not_from_this_result"
        return None if sha256(text) == citation["text_digest"] and text == x["text"] else "bytes_do_not_match"
