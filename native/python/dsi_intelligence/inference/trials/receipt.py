"""The closed form of a trial receipt and the rules that a schema cannot express."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ...core.errors import DsiError

Json = dict[str, Any]
SCHEMA = "dsi.trial-receipt.v1"
_validator = Draft202012Validator(json.loads(Path(__file__).with_name("receipt.v1.json").read_text("utf-8")))
_LIMITS = (
    "A few fixed synthetic prompts with one right answer. They say that a server works, and nothing about research quality.",
    "The control is a script. Its figures are the cost of the path around a model.",
    "Resident memory leaves out the memory of a separate graphics card and counts shared pages of two processes twice.",
    "Nobody has reviewed an answer, so no task is accepted and the cost of an accepted task is not known.",
)


def _rules(r: Json) -> Iterator[str]:
    ran = r["arms"]["candidate"] is not None
    if r["result"] == "completed" and (r["reasons"] or not ran or r["identity"] is None or not r["cleanup"]["prompts_erased"]):
        yield "completed_without_a_full_run"
    if r["result"] != "completed" and not r["reasons"]:
        yield "no_reason"
    if r["result"] == "blocked" and (ran or r["cleanup"]["server_started"]):
        yield "blocked_after_a_start"
    if ran and (r["profile"] is None or r["registry_digest"] is None):
        yield "run_without_identity"
    if r["cleanup"]["prompts_erased"] and not r["cleanup"]["server_gone"]:
        yield "erased_with_a_live_server"


def check_receipt(r: Any) -> Json:
    found = [f"schema:{'/'.join(map(str, e.absolute_path)) or '/'}:{e.validator}" for e in _validator.iter_errors(r)] or list(_rules(r))
    if found:
        raise DsiError("failed", "invalid_trial_receipt", ", ".join(sorted(found)[:8]))
    return r


def seal(body: Json) -> Json:
    extra = () if body["identity"] != "incomplete" else ("The server does not report every part of its identity.",)
    return check_receipt({"schema": SCHEMA, "qualification": "unqualified", "limitations": [*_LIMITS, *extra], **body})
