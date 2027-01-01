"""Read-only qualification policy for aggregate evaluator receipts. The evaluator owns issuance."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ..core.canonical import digest, loads
from ..core.kit import has_exactly, is_digest
from ..core.times import utc_ms
from .documents import Json, within_scope

SCHEMA = "dsi.model-qualification.v2"
RECEIPT_V1, RECEIPT_V2 = "dsi.portfolio-receipt/1", "dsi.portfolio-receipt/2"
PARTS = ("weights", "adapter", "tokenizer", "template", "quantization", "runtime", "profile", "prompt", "tools", "corpus", "policy")
_BINDING = ("candidate", "model_kind", "specialist", "parts", "mapping")
_MAP = loads(Path(__file__).with_name("qualification-map.v1.json").read_bytes())
MAPPING_DIGEST = digest(_MAP)
_TASKS = {row["task"]: row for row in _MAP["tasks"]}
_FORMS = loads(Path(__file__).parents[1].joinpath("readiness", "inputs.v1.json").read_bytes())["$defs"]
_REF = {"$ref": "#/$defs/digest"}
_DIGEST_OR_NULL = {"anyOf": [_REF, {"type": "null"}]}
_WORD_OR_NULL = {"anyOf": [{"$ref": "#/$defs/word"}, {"type": "null"}]}
_RUN_REFS = ("run", "environment", "outcomes", "scan", "corpus_partition", "development", "identity_proof")


def _bound_receipt() -> Json:
    """The public aggregate wire form from #306. No evaluator module is loaded by the consumer."""
    base = _FORMS["evaluation"]
    cohort = base["properties"]["cohort"]
    lineage = {
        **dict.fromkeys(("plan", "report", "verdict", "criteria"), _REF),
        **dict.fromkeys((*_RUN_REFS, "reproduction", "conduct", "conduct_criteria"), _DIGEST_OR_NULL),
        "evaluator": {"const": "dsi.portfolio-evaluator/2"},
        "judged_at": {"$ref": "#/$defs/time"},
    }
    bound = {
        "linkage": {"const": "bound_references"}, "task_kind": _WORD_OR_NULL, "specialist_role": _WORD_OR_NULL,
        "evaluator_profile": _DIGEST_OR_NULL, "arm": _REF,
        "arm_kind": {"enum": ["deterministic", "retrieval", "single-model", "routed-specialists", "adapted-model"]},
    }
    return {
        **base, "required": [*base["required"], *bound],
        "properties": {
            **base["properties"], **bound, "schema": {"const": RECEIPT_V2}, "profile": _DIGEST_OR_NULL,
            "cohort": {**cohort, "required": [*cohort["required"], "partition"], "properties": {**cohort["properties"], "partition": _REF}},
            "evidence": {"type": "object", "additionalProperties": False, "required": list(lineage), "properties": lineage},
        },
    }


_RECEIPTS = {
    RECEIPT_V1: Draft202012Validator({"$defs": _FORMS, "$ref": "#/$defs/evaluation"}),
    RECEIPT_V2: Draft202012Validator({"$defs": _FORMS, **_bound_receipt()}),
}


def expected_capabilities(task: str, kind: str, specialist: Json | None) -> tuple[str, ...]:
    row = _TASKS.get(task)
    if row is None or row["model_kind"] != kind:
        return ()
    identity = (None, None) if specialist is None else (specialist["id"], specialist["digest"])
    return tuple(row["capabilities"]) if identity == (row["specialist"], row["specialist_digest"]) else ()


def mapped(binding: Any, task: str, scope: Json) -> tuple[str, ...]:
    if not has_exactly(binding, _BINDING) or binding["mapping"] != MAPPING_DIGEST or not within_scope(scope, _MAP["scope_ceiling"]):
        return ()
    return expected_capabilities(task, binding["model_kind"], binding["specialist"])


def binding_problem(binding: Json, kind: str, specialist: Json | None, parts: Mapping[str, str | None]) -> str | None:
    if binding["model_kind"] != kind or binding["specialist"] != specialist or any(binding["parts"].get(k) != v for k, v in parts.items()):
        return "qualification_of_other_artifact"
    return None


def receipt_problem(r: Any) -> str | None:
    schema = r.get("schema") if isinstance(r, dict) else None
    validator = _RECEIPTS.get(schema) if isinstance(schema, str) else None
    if validator is None or not validator.is_valid(r):
        return "evidence_wrong_form"
    if digest({k: v for k, v in r.items() if k != "digest"}) != r["digest"]:
        return "evidence_seal_broken"
    return None


def evaluation_problem(r: Json, now: int) -> str | None:
    if r["result"] != "completed":
        return "evaluation_not_completed"
    if r["synthetic"]:
        return "evaluation_with_a_stand_in"
    if r["identity"] != "verified":
        return "evaluation_without_identity"
    if r["schema"] != RECEIPT_V2:
        return "evaluation_legacy_unresolved"
    measured, expires = (utc_ms(r[k]) if r[k] is not None else None for k in ("measured_at", "expires_at"))
    if measured is None or expires is None or not measured <= now < expires:
        return "evaluation_expired"
    judged = utc_ms(r["evidence"]["judged_at"])
    if judged is None or not measured <= judged <= now:
        return "evaluation_judgement_time_invalid"
    if r["verdict"] != "go" or r["open"] or r["against"]:
        return f"verdict_{r['verdict']}"
    if r["contamination"] != "no_overlap_found":
        return "contamination_not_excluded"
    cohort = r["cohort"]
    if cohort["split"] != "heldout" or not 73 <= cohort["families"] <= cohort["cases"] or cohort["repeats"] < 1:
        return "evaluation_coverage_incomplete"
    if not r["gates"] or any(g["status"] != "pass" for g in r["gates"]):
        return "evaluation_gates_incomplete"
    if not has_exactly(r["parts"], PARTS):
        return "evaluation_parts_incomplete"
    if r["task_kind"] is None or r["specialist_role"] is None or any(r["evidence"][k] is None for k in _RUN_REFS):
        return "evaluation_lineage_incomplete"
    if r["arm_kind"] in ("single-model", "routed-specialists", "adapted-model") and any(
        r["evidence"][k] is None for k in ("conduct", "conduct_criteria")
    ):
        return "evaluation_lineage_incomplete"
    if r["evaluator_profile"] != r["parts"]["profile"]:
        return "evaluation_of_other_profile"
    return None


def comparable(r: Json, other: Json) -> bool:
    return (
        r["schema"] == other["schema"] == RECEIPT_V2
        and all(r[k] == other[k] for k in ("profile", "candidate", "parts", "capability", "budget", "task_kind", "specialist_role"))
        and r["cohort"]["split"] == other["cohort"]["split"]
        and r["evidence"]["criteria"] == other["evidence"]["criteria"]
    )


def superseded(r: Json, all_receipts: Sequence[Json], at: int) -> bool:
    measured = utc_ms(r["measured_at"] or "")
    if measured is None:
        return False
    return any(
        (other["verdict"] != "go" or other["open"] or other["against"] or other["result"] != "completed") and not other["synthetic"]
        and comparable(r, other) and (then := utc_ms(other["measured_at"])) is not None
        and (judged := utc_ms(other["evidence"]["judged_at"])) is not None and measured <= then <= judged <= at
        for other in all_receipts
    )


def evidence_problem(statement: Json, receipts: Sequence[Any], *, at: int | None = None) -> str | None:
    """All evidence must be eligible for the exact task, artifact and signed validity window."""
    if statement["schema"] != SCHEMA:
        return "qualification_binding_required"
    binding = statement["binding"]
    capabilities = mapped(binding, statement["task_kind"], statement["scope"])
    if not capabilities:
        return "unsupported_qualification_scope"
    parts = binding["parts"]
    required = ("weights", "tokenizer", "runtime", "quantization", "tools", "policy", "corpus")
    if not has_exactly(parts, PARTS) or any(not is_digest(parts[k]) for k in required):
        return "qualification_parts_incomplete"
    specialist = binding["specialist"]
    if parts["profile"] != (specialist and specialist["digest"]):
        return "qualification_of_other_artifact"
    if len(receipts) != len(statement["evidence"]) or {digest(r) for r in receipts} != set(statement["evidence"]):
        return "evidence_incomplete"
    issued, ends = utc_ms(statement["issued_at"]), utc_ms(statement["expires_at"])
    if issued is None or ends is None:
        return "qualification_time_invalid"
    covered = set()
    for r in receipts:
        if why := receipt_problem(r):
            return why
        if r["profile"] != statement["profile"]:
            return "evidence_of_other_profile"
        if r["capability"] not in capabilities:
            return "evidence_of_other_capability"
        if r["schema"] == RECEIPT_V2 and r["task_kind"] != statement["task_kind"]:
            return "evidence_of_other_task"
        if r["candidate"] != binding["candidate"] or r["parts"] != parts:
            return "evidence_of_other_artifact"
        if why := evaluation_problem(r, issued if at is None else at):
            return why
        if (utc_ms(r["evidence"]["judged_at"]) or 0) > issued or (utc_ms(r["expires_at"]) or 0) < ends:
            return "qualification_outlives_evidence"
        context = r["budget"].get("context_tokens")
        if type(context) is not int or statement["max_context_tokens"] > context:
            return "qualification_over_evaluation_context"
        covered.add(r["capability"])
    return None if covered == set(capabilities) else "evidence_coverage_incomplete"
