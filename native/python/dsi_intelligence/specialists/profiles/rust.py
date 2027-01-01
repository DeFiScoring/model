"""Connects the Rust program `dsi-domain-tools` (#214) to the tool port of the specialists.

The client of `domain_tools` asks and checks. This module only translates the form, so no figure changes on the way and a
partial result stays partial.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.kit import is_int
from ...domain_tools.calls import Binding, Deployment, Evidence, domain_call
from ...domain_tools.client import Calculation
from .tools import RECEIPT, DomainTools, native_notes, too_long

Json = dict[str, Any]
_STATUS = {"calculated": "ok", "partial": "partial", "abstained": "unknown"}


def _receipt(request: Json, c: Calculation, *, synthetic: bool) -> Json:
    tool, status, reason, output = c.receipt["tool"], _STATUS[c.state], c.reason, c.result
    if output is not None and too_long(output):
        # A part of it would look like the whole, so nothing of it is shown.
        status, reason, output = "refused", "result_too_long_to_cite", None
    return {
        "schema": RECEIPT, "method": request["method"], "engine": {"name": tool["name"], "version": tool["version"], "build_digest": tool["digest"]},
        "request_digest": digest(request), "status": status, "reason": reason, "output": output, "units": {}, "notes": native_notes(c.receipt),
        "basis": c.receipt["basis"], "output_digest": None if output is None else digest(output), "synthetic": synthetic, "origin": c.receipt,
    }


def _binding(client: Any, request: Json, evidence: list[Evidence]) -> tuple[Binding | None, str | None]:
    named = [e for e in evidence if e.deployment_id is not None]
    if not named:
        return None, None
    target = request["subject"]["deployment"]
    deployment = None
    if target is not None:
        if any(e.deployment_id != target for e in named):
            fail("refused", "tool_input_of_another_deployment")
        anchors = [e for e in named if e.basis == "observed" and e.chain_id is not None and e.position is not None and e.block_hash is not None]
        if not anchors or len({(e.chain_id, e.position, e.block_hash) for e in anchors}) != 1:
            fail("refused", "tool_deployment_observation_unresolved")
        chosen = anchors[0]
        assert chosen.chain_id is not None and chosen.position is not None and chosen.block_hash is not None
        deployment = Deployment(id=target, chain_id=chosen.chain_id, position=chosen.position, block_hash=chosen.block_hash, evidence_digest=chosen.digest)
    versions = [m["version"] for m in client.methods()["methods"] if m["id"] == request["method"]]
    if len(versions) != 1:
        fail("refused", "tool_method_version_unresolved")
    version = versions[0]
    return client.binding_for(request["method"], version, deployment=deployment), version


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
        binding, version = _binding(client, request, used)
        question = domain_call(
            request["method"], request["inputs"], as_of=request["as_of"], revision=request["revision"], evidence=used,
            max_age_seconds=request["max_age_seconds"] or max_age_seconds, chain_id=request["chain_id"], numeraire=request["numeraire"],
            binding=binding, method_version=version,
        )
        return _receipt(request, client.calculate(question, classification=request["classification"]), synthetic=synthetic)

    return call
