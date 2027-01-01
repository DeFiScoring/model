"""Frozen comparison inputs and their join to independently issued portfolio evidence."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ..core.canonical import digest, is_digest, same, sealed
from ..core.times import utc_ms
from ..learning.options import OPTIONS
from ..protocol.values import exactly, get, is_count, is_list, is_number
from .state import scope_within

Json = dict[str, Any]
COMPARISON = "dsi.adaptation-comparison/1"
RECEIPT = "dsi.portfolio-receipt/2"
LINKS = ("control", "candidate", "profile", "corpus", "configuration", "plan", "rehearsal_profile", "rollback_profile")
FIELDS = ("schema", "digest", *LINKS, "option", "task_kind", "scope", "context_tokens", "frozen_at", "window")


def comparison_problems(value: Any) -> list[str]:
    if not sealed(value) or not exactly(value, FIELDS) or value["schema"] != COMPARISON:
        return ["comparison_unresolved"]
    window = value["window"]
    if not exactly(window, ("from", "through")):
        return ["comparison_window_invalid"]
    frozen, start, end = [utc_ms(v) for v in (value["frozen_at"], window["from"], window["through"])]
    found = [] if frozen is not None and start is not None and end is not None and frozen < start <= end else ["comparison_window_invalid"]
    if not all(is_digest(value[k]) for k in LINKS) or value["control"] == value["candidate"]:
        found.append("comparison_identity_invalid")
    if (
        value["option"] not in OPTIONS
        or not isinstance(value["task_kind"], str)
        or not re.fullmatch(r"[a-z][a-z0-9_]{0,59}", value["task_kind"])
        or not scope_within(value["scope"], value["scope"])
        or not is_count(value["context_tokens"], 1)
    ):
        found.append("comparison_scope_invalid")
    return found


def evidence_links(receipt: Json, comparison: Json, result: Json, *, decided_at: str) -> list[str]:
    """Compare the public report and exact arm references with the pre-registered inputs."""
    if receipt.get("schema") != RECEIPT:
        return ["receipt_lineage_unresolved"]
    checks = (
        (receipt.get("candidate") == comparison["candidate"], "receipt_of_other_candidate"),
        (receipt.get("profile") == comparison["profile"], "receipt_of_other_profile"),
        (receipt.get("task_kind") == comparison["task_kind"], "receipt_for_other_task"),
        (get(receipt, "parts", "corpus") == comparison["corpus"], "receipt_for_other_corpus"),
        (isinstance(receipt.get("parts"), Mapping) and digest(receipt["parts"]) == comparison["configuration"], "receipt_for_other_configuration"),
        (get(receipt, "evidence", "plan") == comparison["plan"], "receipt_for_other_plan"),
        (get(receipt, "cohort", "split") == "heldout", "receipt_not_heldout"),
        (is_count(tokens := get(receipt, "budget", "context_tokens"), 1) and tokens >= comparison["context_tokens"], "receipt_context_too_small"),
        (
            get(receipt, "linkage") == "bound_references"
            and all(is_digest(get(receipt, "evidence", k)) for k in ("run", "outcomes", "scan", "corpus_partition", "criteria", "identity_proof")),
            "receipt_lineage_incomplete",
        ),
    )
    found = [code for ok, code in checks if not ok]
    pairs = receipt.get("comparisons")
    arm = receipt.get("arm")
    matched = (
        [
            pair
            for pair in pairs
            if get(pair, "arm") == arm
            and is_digest(other := get(pair, "against"))
            and other != arm
            and get(pair, "against_candidate") == comparison["control"]
            and is_digest(get(pair, "against_run"))
        ]
        if is_digest(arm) and is_list(pairs)
        else []
    )
    if len(matched) != 1:
        found.append("receipt_for_other_control")
    elif not _paired_gain(matched[0], result):
        found.append("receipt_gain_mismatch")
    start, end, measured, judged, decided = [
        utc_ms(v)
        for v in (
            comparison["window"]["from"],
            comparison["window"]["through"],
            receipt.get("measured_at"),
            get(receipt, "evidence", "judged_at"),
            decided_at,
        )
    ]
    if start is None or end is None or measured is None or judged is None or decided is None or not (start <= measured <= end and measured <= judged <= decided):
        found.append("receipt_outside_evaluation_window")
    return found


def _paired_gain(pair: Json, result: Json) -> bool:
    """The selected option and its receipt must report the same gain over this exact control."""
    difference, interval, corrected = pair.get("difference"), pair.get("ci95"), pair.get("sign_test_p_holm")
    threshold = result.get("min_effect")
    return (
        is_number(difference)
        and is_number(threshold)
        and 0 < threshold <= difference <= 1
        and is_list(interval)
        and len(interval) == 2
        and all(map(is_number, interval))
        and 0 < interval[0] <= interval[1] <= 1
        and is_number(corrected)
        and 0 <= corrected < 0.05
        and same(difference, result.get("difference"))
        and same(interval, result.get("ci95"))
    )
