"""Bind a financial assertion to the exact field it quotes from a checked tool receipt."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from ...core.canonical import digest
from ...core.kit import is_digest
from .marks import result_mark
from .tools import _leaves, native_origin, rendered_unit

Json = dict[str, Any]
_METHODS = ("exposure.", "lending.", "liquidity.", "oracle.", "stress.")
_ESTIMATE_METHODS = ("lab.experiment.summary", "lab.factor.summary")
_ESTIMATE_UNIT = "(research estimate)"
KINDS = ("computed_figure", "scenario_result", "classification")
_NUMBER = re.compile(r"-?\d{1,100}(?:\.\d{1,100}|/[1-9]\d{0,99})?", re.ASCII)
_PATH = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*", re.ASCII)
_UNIT = re.compile(r"[A-Za-z%][A-Za-z0-9%_./-]*(?: [A-Za-z0-9%_./-]+){0,3}", re.ASCII)
_HEALTH = re.compile(r"positions\.([0-9]{1,4})\.(contract|current)\.health_at_(least|most)")
_LOWEST = re.compile(r"(contract|current)\.lowest_health(?:_(at_most))?")
_POSITION = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def binds_fields(receipt: Mapping[str, Any]) -> bool:
    return receipt["method"].startswith(_METHODS) or receipt["method"] in _ESTIMATE_METHODS


@dataclass(frozen=True, slots=True)
class Field:
    path: str
    value: str
    unit: str
    printed_unit: str

    @property
    def line(self) -> str:
        return f"{self.path}: {self.value}" + (f" {self.printed_unit}" if self.printed_unit else "")


def _implicit_unit(receipt: Mapping[str, Any], path: str) -> str | None:
    method = receipt["method"]
    if method == "exposure.loan_to_value" and path in ("loan_to_value", "ratio"):
        return "ratio"
    if path == "age" and (method.startswith("oracle.") or receipt["reason"] == "price_stale"):
        return "seconds"
    if path == "answer" and method == "oracle.reading":
        return "raw_feed_units"
    if (method, path) in (("liquidity.constant_product", "amount_out"), ("liquidity.depth", "filled"), ("liquidity.depth", "unfilled")):
        return "raw_token_units"
    if method == "exposure.positions" and (_HEALTH.fullmatch(path) or _LOWEST.fullmatch(path)):
        return "ratio"
    return None


def _fields(receipt: Mapping[str, Any], request: Mapping[str, Any]) -> list[Field]:
    fields = []
    leaves = _leaves(receipt["output"])
    counts = Counter(path for path, _ in leaves)
    for path, value in leaves:
        if counts[path] != 1 or not _PATH.fullmatch(path) or not _NUMBER.fullmatch(value):
            continue
        explicit = rendered_unit(receipt, request, path)
        if receipt["method"] in _ESTIMATE_METHODS:
            if explicit == _ESTIMATE_UNIT:
                fields.append(Field(path, value, "research estimate", explicit))
            continue
        if not isinstance(explicit, str) or (explicit and not _UNIT.fullmatch(explicit)):
            continue
        unit = explicit or _implicit_unit(receipt, path)
        if unit and _UNIT.fullmatch(unit):
            fields.append(Field(path, value, unit, explicit))
    return fields


def _sentences(field: Field, receipt: Mapping[str, Any]) -> set[str]:
    value = field.value
    label = field.path.replace("_", " ")
    if result_mark(receipt) == "estimated":
        if receipt["status"] != "ok":
            return set()
        if field.path == "estimate":
            return {f"The research estimate {verb} {value}." for verb in ("is", "was")}
        if field.path == "mean_relation":
            label = "mean rank relation"
        return {f"The research estimate of the {label} {verb} {value}." for verb in ("is", "was")}
    amount = f"{value} {field.printed_unit}" if field.printed_unit else value
    scenario = result_mark(receipt) == "simulated"
    if receipt["method"] == "exposure.positions":
        return _portfolio_sentences(field, receipt, scenario)
    if receipt["status"] == "partial":
        if receipt["reason"] == "price_stale" and field.path == "age" and field.unit == "seconds":
            return {f"The age is {value} and the price is stale.", f"The price is stale, at an age of {value} seconds."}
        if receipt["method"] == "liquidity.depth" and receipt["reason"] == "book_exhausted" and field.path == "unfilled":
            return {f"In this scenario the sale is incomplete: {value} units stay unsold."}
        return set()
    names = {label, "computed " + label}
    if field.path == "loan_to_value" and field.unit == "ratio":
        names.add("ratio")
    amounts = {amount, f"{value} {field.unit}"}
    sentences = {f"The {name} {verb} {shown}." for name in names for verb in ("is", "was") for shown in amounts}
    if not scenario:
        return sentences
    sentences = {f"In this {mode}scenario {line[0].lower()}{line[1:]}" for mode in ("", "simulated ") for line in sentences}
    if receipt["method"] == "liquidity.constant_product" and field.path == "amount_out" and field.unit == "raw_token_units":
        sentences.update({f"In this scenario the pool gives {value}.", f"In this scenario the pool gives {value} raw token units."})
    if receipt["method"] == "liquidity.depth" and field.path == "filled" and field.unit == "raw_token_units":
        sentences.add(f"In this scenario {value} units are sold.")
    if field.path == "loss" and field.printed_unit:
        sentences.add(f"In this simulated scenario the loss will reach {amount}.")
    return sentences


def _position(field: Field, receipt: Mapping[str, Any]) -> str | None:
    match = _HEALTH.fullmatch(field.path)
    if match is None:
        return None
    index = int(match[1])
    positions = receipt["output"].get("positions")
    if not isinstance(positions, list) or index >= len(positions) or not isinstance(positions[index], Mapping):
        return None
    name = positions[index].get("id")
    return name if isinstance(name, str) and _POSITION.fullmatch(name) else None


def _portfolio_sentences(field: Field, receipt: Mapping[str, Any], scenario: bool) -> set[str]:
    partial = receipt["status"] == "partial"
    position = _position(field, receipt)
    if position and (match := _HEALTH.fullmatch(field.path)):
        label = f"{match[2]} health of {position} is at {match[3]}"
    elif (match := _LOWEST.fullmatch(field.path)) and (match[2] is not None or not partial):
        label = f"lowest {match[1]} health is" + (" at most" if match[2] else "")
    else:
        return set()
    if partial:
        prefix = "In this incomplete scenario portfolio, the" if scenario else "In this incomplete portfolio, the"
    else:
        prefix = "In this scenario, the" if scenario else "The"
    return {f"{prefix} {label} {field.value}."}


def _proof(evidence: str, receipt: Json, request: Json, field: Field) -> Json:
    native = native_origin(receipt)
    deployment = native.get("binding", {}).get("deployment") if native else None
    mark = result_mark(receipt)
    return {
        "evidence": evidence, "method": receipt["method"], "request_digest": receipt["request_digest"], "receipt_digest": digest(receipt),
        "input_digest": digest(request["inputs"]), "rust_call_digest": native["call_digest"] if native else None,
        "output_digest": receipt["output_digest"], "engine_digest": receipt["engine"]["build_digest"],
        "rust_receipt_digest": digest(native) if native else None, "observations": native["evidence"] if native else [],
        "method_version": native["method"]["version"] if native else None, "engine_version": receipt["engine"]["version"],
        **({"position_id": name} if receipt["method"] == "exposure.positions" and (name := _position(field, receipt)) else {}),
        "subject": request["subject"], "chain_id": deployment["chain_id"] if deployment else request["chain_id"], "effective_at": request["as_of"],
        **({"deployment_binding": deployment} if deployment else {}),
        "basis": receipt["basis"], "mark": mark, "scenario_digest": receipt["request_digest"] if mark == "simulated" else None,
        **({"experiment_digest": request["inputs"]["experiment"]} if mark == "estimated" else {}),
        "field": field.path, "value": field.value, "unit": field.unit, "status": receipt["status"], "reason": receipt["reason"],
        "synthetic": receipt["synthetic"], "warnings": receipt["notes"],
    }


def _comparison(claim: Mapping[str, Any], kind: str, evidence: str, receipt: Json, request: Json,
                fields: Mapping[str, Field]) -> Json | None:
    # This method returns contemporaneous debt and collateral in the same unit of account for one position.
    if kind != "computed_figure" or receipt["method"] != "exposure.loan_to_value" or receipt["status"] != "ok" or receipt["basis"] != "observed":
        return None
    debt, collateral = fields.get("debt"), fields.get("collateral")
    if debt is None or collateral is None or debt.unit != collateral.unit:
        return None
    relation = "equal to" if Fraction(debt.value) == Fraction(collateral.value) else (
        "less than" if Fraction(debt.value) < Fraction(collateral.value) else "greater than")
    debt_units, collateral_units = f"{debt.value} {debt.unit}", f"{collateral.value} {collateral.unit}"
    if claim["text"] != f"The debt of {debt_units} is {relation} the collateral of {collateral_units}.":
        return None
    return {**_proof(evidence, receipt, request, debt), "comparison": {"relation": relation, "field": "collateral", "value": collateral.value}}


def bind_calculation(
    claim: Mapping[str, Any], kind: str, cited: Sequence[tuple[str, Json, Json]], task: Mapping[str, Any],
) -> tuple[Json | None, str | None]:
    """The quote must select exact fields of one receipt, even when two receipts print the same number."""
    if claim["contested"]:
        return None, "calculation_sources_disagree"
    if len(cited) > 1:
        return None, "calculation_field_ambiguous"
    quoted = claim["quote"].splitlines()
    if not cited or not 1 <= len(quoted) <= 2 or len(set(quoted)) != len(quoted):
        return None, "calculation_field_required"
    evidence, receipt, request = cited[0]
    if request["subject"] != task["subject"]:
        return None, "calculation_origin_required"
    mark = result_mark(receipt)
    if mark == "estimated":
        if receipt["engine"]["name"] != "quant-lab" or not is_digest(request["inputs"].get("experiment")):
            return None, "calculation_origin_required"
    elif not receipt["synthetic"]:
        native = native_origin(receipt)
        if native is None or (request["subject"]["deployment"] and not native.get("binding", {}).get("deployment")):
            return None, "calculation_origin_required"
    if kind == "scenario_result" and mark == "calculated":
        return None, "calculation_basis_mismatch"
    found = {f.path: f for f in _fields(receipt, request)
             if f.line in quoted or (mark == "estimated" and f"{f.path}: {f.value}" in quoted)}
    if len(found) != len(quoted):
        return None, "calculation_field_required"
    if len(found) == 2:
        comparison = _comparison(claim, kind, evidence, receipt, request, found)
        return (comparison, None) if comparison else (None, "calculation_comparison_mismatch")
    field = next(iter(found.values()))
    if receipt["status"] not in ("ok", "partial") or claim["text"] not in _sentences(field, receipt):
        return None, "calculation_field_mismatch"
    return _proof(evidence, receipt, request, field), None
