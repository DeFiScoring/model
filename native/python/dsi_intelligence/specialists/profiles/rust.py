"""Connects the Rust program `dsi-domain-tools` (#214) to the tool port of the specialists.

The client of `domain_tools` asks and checks. This module only translates the form, so no figure changes on the way and a
partial result stays partial. One result is made stricter: an assurance claim that `applies` was never compared in full (#230).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.kit import is_int
from ...domain_tools.calls import Evidence, domain_call
from ...domain_tools.client import Calculation
from .tools import RECEIPT, DomainTools, too_long

Json = dict[str, Any]
_STATUS = {"calculated": "ok", "partial": "partial", "abstained": "unknown"}


def _notes(receipt: Mapping[str, Any]) -> list[str]:
    m = receipt["method"]
    return [f"units: {m['units']}", f"rounding: {m['rounding']}", *(f"assumption: {a}" for a in m["assumptions"])]


def _receipt(request: Json, c: Calculation, *, synthetic: bool) -> Json:
    tool, status, reason, output = c.receipt["tool"], _STATUS[c.state], c.reason, c.result
    if output is not None and too_long(output):
        # A part of it would look like the whole, so nothing of it is shown.
        status, reason, output = "refused", "result_too_long_to_cite", None
    if status == "ok" and request["method"] == "assurance.claim" and output["state"] == "applies":
        # "applies" means that nothing recorded speaks against the claim. It has no row for the chain, for dependencies without a
        # record or for withdrawn sources, so it is never a finished comparison. This ends when the program returns the projection of #230.
        status, reason = "partial", "comparison_incomplete"
    return {
        "schema": RECEIPT, "method": request["method"], "engine": {"name": tool["name"], "version": tool["version"], "build_digest": tool["digest"]},
        "request_digest": digest(request), "status": status, "reason": reason, "output": output, "units": {}, "notes": _notes(c.receipt),
        "basis": c.receipt["basis"], "output_digest": None if output is None else digest(output), "synthetic": synthetic, "origin": c.receipt,
    }


def rust_tools(client: Any, *, admitted: Mapping[str, Evidence], max_age_seconds: int, synthetic: bool) -> DomainTools:
    """call(request) for run_specialist(). client: what `domain_tools.client.connect()` returns.

    admitted: digest -> the record of an input that the host has admitted. A request that names any other digest, or none, is
    refused: the result counts as admitted evidence, so its input has to be that too.
    max_age_seconds: the limit for a task that names none. synthetic: true when any of the inputs is made up. The program cannot know.
    """
    if not is_int(max_age_seconds, 1) or not isinstance(synthetic, bool):
        fail("usage", "bad_tool_settings")
    if any(e.digest != name for name, e in admitted.items()):
        fail("usage", "tool_input_misnamed")

    def call(request: Json) -> Json:
        asked = request["evidence_digests"]
        if not asked:
            fail("usage", "tool_input_without_evidence")
        if any(d not in admitted for d in asked):
            fail("refused", "tool_input_not_admitted")
        used, chains = [admitted[d] for d in asked], request["subject_chains"]
        # Rust compares the chain of the input only for a method that is about one chain.
        if request["chain_id"] is None and chains and any(e.chain_id is not None and e.chain_id not in chains for e in used):
            fail("refused", "tool_input_of_another_chain")
        question = domain_call(
            request["method"], request["inputs"], as_of=request["as_of"], revision=request["revision"], evidence=used,
            max_age_seconds=request["max_age_seconds"] or max_age_seconds, chain_id=request["chain_id"], numeraire=request["numeraire"],
        )
        return _receipt(request, client.calculate(question, classification=request["classification"]), synthetic=synthetic)

    return call
