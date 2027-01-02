"""Offline reading views of a host-pinned specialist answer."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.kit import has_exactly, is_digest
from .marks import MARKS
from .run import SCHEMA

Json = dict[str, Any]
_GUIDES = {
    "beginner": "Start with what the evidence says. The label before each statement tells you how it was obtained.",
    "professional": "Read the claim with its source quotation and cutoff. Treat incomplete measurements as partial.",
    "institutional": "Use the receipt, request and output digests to reconcile each calculation with the evidence recorded for this cutoff.",
}


def _reading_lines(claim: Json, audience: str) -> list[str]:
    mark = claim["mark"]
    support = " (needs review)" if claim["support"] == "needs_review" else ""
    contested = " (sources disagree)" if claim["contested"] else ""
    lines = [f"{mark.capitalize()}{support}{contested} — {claim['text']}"]
    if audience == "beginner":
        lines.append(MARKS[mark])
    else:
        lines += [f"Source quotation: {claim['quote']}", f"Evidence: {', '.join(claim['evidence'])}"]
    if claim["questions"]:
        lines.append(f"Open questions: {', '.join(claim['questions'])}")
    if calc := claim.get("calculation"):
        label = calc["field"].replace("_", " ")
        lines.append(f"Bound field: {label} = {calc['value']} {calc['unit']}")
        if calc["status"] == "partial":
            lines.append(f"Incomplete calculation: {calc['reason']}")
        lines.extend(f"Calculation warning: {note}" for note in calc["warnings"])
        if audience == "institutional":
            lines += [
                f"Method and field: {calc['method']} / {calc['field']}",
                f"Calculation receipt: {calc['receipt_digest']}",
                f"Request: {calc['request_digest']}",
                f"Output: {calc['output_digest']}",
                f"Engine: {calc['engine_digest']}",
            ]
            if calc["scenario_digest"]:
                lines.append(f"Scenario: {calc['scenario_digest']}")
    return lines


def explain(packet: Mapping[str, Any], *, current_digest: str, audience: str) -> Json:
    """Render a guarded answer selected by a trusted caller.

    The caller obtains the current admitted answer digest independently of the
    packet to render. After a correction or withdrawal, a previously admitted
    packet must not supply that pin. This check is a binding, not an admission.
    """
    if audience not in _GUIDES:
        fail("usage", "explanation_audience_unknown")
    if not is_digest(current_digest):
        fail("usage", "explanation_current_digest_required")
    receipt = packet.get("receipt")
    binding = receipt.get("subject") if isinstance(receipt, Mapping) else None
    if packet.get("schema") != SCHEMA or not has_exactly(binding, ("kind", "digest")) or binding["kind"] != "packet":
        fail("usage", "explanation_packet_malformed")
    if binding["digest"] != current_digest:
        fail("drift", "explanation_packet_not_current")
    body = {k: v for k, v in packet.items() if k != "receipt"}
    if digest(body) != current_digest:
        fail("drift", "explanation_packet_altered")

    task = packet["task"]
    lines = ["Research evidence review", _GUIDES[audience], f"Evidence cutoff: {task['as_of']}"]
    subject = task["subject"]
    for label, value in (("Protocol", subject["protocol"]), ("Version", subject["version"]), ("Deployment", subject["deployment"])):
        if value is not None:
            lines.append(f"{label}: {value}")
    if subject["chain_ids"]:
        lines.append(f"Chains: {', '.join(subject['chain_ids'])}")
    if audience == "institutional":
        lines += [f"Source revision: {task['revision']}", f"Specialist answer: {current_digest}"]

    claims = packet["claims"]
    if packet["status"] == "abstained":
        lines.append(f"No supported answer at this cutoff ({packet['reason']}).")
    for claim in claims:
        lines.extend(_reading_lines(claim, audience))
    withheld = len(packet["answer"]["rejected_claims"])
    if withheld:
        lines.append(f"Withheld statements: {withheld}.")
    if packet["uncertainty"]:
        lines.append(f"Uncertainty: {', '.join(packet['uncertainty'])}")
    if packet["escalation"]["needed"]:
        lines.append(f"Human review: {', '.join(packet['escalation']['reasons'])}")
    lines.extend(packet["limitations"])
    return {
        "audience": audience,
        "packet_digest": current_digest,
        "status": packet["status"],
        "reason": packet["reason"],
        "as_of": task["as_of"],
        "subject": deepcopy(subject),
        "claims": deepcopy(claims),
        "withheld": withheld,
        "uncertainty": list(packet["uncertainty"]),
        "escalation": deepcopy(packet["escalation"]),
        "text": "\n".join(lines) + "\n",
    }
