"""Validation for the shared DSI contracts: JSON Schema plus the rules a schema cannot express.

The schemas are the files in /contracts. The problem list equals that of the legacy validator, so receipts agree.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from .canonical import digest, u16
from .errors import DsiError, fail
from .fast import compile_schema
from .jsre import js
from .resources import contract_json
from .times import utc_ms

CONTRACTS = ("task", "evidence", "citation", "permission", "decision", "receipt")


def _pattern(_v: Any, pattern: str, instance: Any, _s: Any) -> Iterator[ValidationError]:
    if isinstance(instance, str) and not js(pattern, "u").search(instance):
        yield ValidationError("pattern")


def _load(name: str) -> dict[str, Any]:
    schema = contract_json(f"schemas/{name}.v1.schema.json")
    # jsonschema picks a stock validator for a referenced file that names its dialect. That one would lose the strict
    # pattern rule below, and accept a digest with a newline after it. All files here have the same dialect.
    if schema.pop("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ValueError("a shared schema uses another dialect")
    return schema


_common = _load("common")
_schemas = {n: _load(n) for n in CONTRACTS}
_registry: Registry = Registry().with_resources([(s["$id"], DRAFT202012.create_resource(s)) for s in (_common, *_schemas.values())])
_Validator = extend(Draft202012Validator, {"pattern": _pattern})
_validators = {n: _Validator(s, registry=_registry) for n, s in _schemas.items()}
# Nearly every value that is checked is valid, and the real validator takes about 0.2 ms for one.
_certainly_valid = {n: compile_schema(s, {f"{m}.v1.schema.json": x for m, x in (("common", _common), *_schemas.items())}) for n, s in _schemas.items()}

#: Roles of the control plane. Every other role except human-owner is a specialist.
SERVICE_ROLES: tuple[str, ...] = tuple(_common["$defs"]["service_role"]["enum"])
SPECIALIST_ROLES: tuple[str, ...] = tuple(r for r in _common["$defs"]["role"]["enum"] if r != "human-owner" and r not in SERVICE_ROLES)

_PLAIN = js(r"^(?!\/)(?!.*(?:^|\/)\.{1,2}(?:\/|$))(?!.*\/\/)[^\u0000-\u001f\u007f\u2028\u2029\\]+$")


def in_scope(path: object, scopes: Iterable[str]) -> bool:
    """True when a path is inside a scope: an exact path, or a prefix that ends in "/".

    A path such as `src/a/../../b` is in no scope, so ask about the allowed scope too and never only whether a path is
    excluded. A name without the final "/" is one file, never a directory.
    """
    return isinstance(path, str) and bool(_PLAIN.search(path)) and any(path.startswith(s) if s.endswith("/") else path == s for s in scopes)


_ORDER = {
    "decision": ("decided_at", "expires_at"), "permission": ("requested_at", "expires_at"),
    "receipt": ("started_at", "finished_at"), "task": ("created_at", "updated_at"),
}
TERMINAL_STATES = ("verified", "rejected", "expired")
Add = Callable[[str], None]


def _citation(c: dict[str, Any], add: Add) -> None:
    if c["kind"] == "git" and c["end_line"] < c["start_line"]:
        add("line_range_reversed")
    if c["kind"] == "git" and c["end_byte"] <= c["start_byte"]:
        add("byte_range_empty")
    if c["kind"] == "document" and "end_char" in c["locator"] and c["locator"]["end_char"] <= c["locator"]["start_char"]:
        add("char_range_empty")


def _evidence(e: dict[str, Any], add: Add) -> None:
    if e["kind"] == "model-output" and e["trust"] not in ("untrusted", "unreviewed"):
        add("model_output_cannot_be_trusted")
    if e["produced_by"]["kind"] == "model" and e["trust"] in ("deterministic", "reviewed"):
        add("model_cannot_vouch_for_itself")
    if e["admission"] == "admitted" and e["trust"] == "untrusted":
        add("untrusted_evidence_admitted")
    if e["admission"] == "admitted" and not e["citations"] and not e["parents"]:
        add("admitted_without_provenance")
    if e["id"] in e["parents"]:
        add("evidence_is_its_own_parent")
    for c in e["citations"]:
        _citation(c, add)


def _task(t: dict[str, Any], add: Add) -> None:
    write, lease, terminal = t["scope"]["write"], t["lease"], t["state"] in TERMINAL_STATES
    if t["mode"] == "read-only" and write:
        add("read_only_task_has_write_scope")
    if t["mode"] == "read-only" and lease:
        add("read_only_task_has_lease")
    if t["mode"] == "write" and t["state"] != "proposed" and not write:
        add("write_task_without_write_scope")
    if t["mode"] == "write" and t["state"] in ("leased", "running") and not lease:
        add("writer_without_lease")
    if terminal != (t["terminal_reason"] is not None):
        add("terminal_reason_mismatch")
    if terminal and lease:
        add("terminal_task_holds_lease")
    if t["parent"] == t["id"] or t["id"] in t["depends_on"]:
        add("task_depends_on_itself")


def _decision(d: dict[str, Any], add: Add) -> None:
    if d["kind"] == "human-approval" and d["decided_by"]["kind"] != "human":
        add("approval_not_by_human")
    if d["kind"] == "permission" and d["decided_by"]["kind"] == "model":
        add("permission_decided_by_model")
    if d["kind"] == "permission" and d["policy_digest"] is None:
        add("permission_without_policy")


def _receipt(r: dict[str, Any], add: Add) -> None:
    n, ids, blocked = {"passed": 0, "failed": 0, "skipped": 0, "not_run": 0}, set(), False
    for c in r["checks"]:
        n[c["outcome"]] += 1
        if c["id"] in ids:
            add("duplicate_check_id")
        ids.add(c["id"])
        blocked = blocked or (c["required"] and c["outcome"] in ("skipped", "not_run"))
        if c["outcome"] == "passed" and c["exit_code"] not in (None, 0):
            add("passed_check_with_nonzero_exit")
    if any(n[k] != r["counts"][k] for k in n):
        add("counts_do_not_match_checks")
    if r["result"] != ("failed" if n["failed"] else "incomplete" if blocked or not n["passed"] else "passed"):
        add("result_does_not_follow_from_checks")
    if r["independent"] and r["author"]["id"] == r["verifier"]["id"]:
        add("verifier_is_author")


_RULES: dict[str, Callable[[dict[str, Any], Add], None]] = {
    "citation": _citation, "evidence": _evidence, "task": _task, "decision": _decision, "receipt": _receipt, "permission": lambda _p, _a: None,
}


def _dates(value: Any, add: Add) -> None:
    if isinstance(value, list | tuple):
        for v in value:
            _dates(v, add)
    elif isinstance(value, dict):
        for k, v in value.items():
            if (k.endswith("_at") or k == "at") and isinstance(v, str):
                if utc_ms(v) is None:
                    add("impossible_date")
            else:
                _dates(v, add)


def _flat(errors: Iterable[ValidationError]) -> Iterator[tuple[str, str]]:
    for e in errors:
        at = "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in e.absolute_path)
        yield at or "/", str(e.validator)
        # The legacy validator names the condition as well as what broke inside it.
        schema_path = list(e.absolute_schema_path)
        for i, step in enumerate(schema_path):
            if step in ("if", "then", "else") and i and isinstance(e.schema, dict):
                depth = len(e.absolute_path) - _descended(schema_path[i + 1 :])
                yield "".join("/" + str(p) for p in list(e.absolute_path)[:depth]) or "/", "if"
        yield from _flat(e.context or [])


def _descended(rest: Sequence[Any]) -> int:
    """How many instance levels a schema path goes down."""
    n, it = 0, iter(rest)
    for step in it:
        if step in ("properties", "patternProperties", "prefixItems"):
            next(it, None)
            n += 1
        elif step in ("items", "additionalProperties", "contains"):
            n += 1
    return n


def problems(name: str, value: Any) -> list[str]:
    """A sorted list of problems. Empty means valid. Values are never echoed, only locations."""
    validator = _validators.get(name) or fail("usage", "unknown_contract")
    errors = [] if _certainly_valid[name](value) else list(validator.iter_errors(value))
    if errors:
        return sorted({f"schema:{at}:{keyword}" for at, keyword in _flat(errors)}, key=u16)
    found: set[str] = set()
    add: Add = lambda code: found.add(f"rule:{code}")
    _dates(value, add)
    if name in _ORDER:
        start, end = (utc_ms(value[k]) for k in _ORDER[name])
        if start is not None and end is not None and end < start:
            add("time_range_reversed")
    _RULES[name](value, add)
    return sorted(found)


def assert_contract(name: str, value: Any) -> Any:
    """Returns the value when valid, otherwise raises a usage error that lists the problems."""
    found = problems(name, value)
    if found:
        raise DsiError("usage", f"invalid_{name}", ", ".join(found[:8]))
    return value


def decision_allows(decision: Any, *, kind: str, subject_kind: str, subject: Any, at: str) -> tuple[bool, str]:
    """Whether a decision allows this exact subject at this time. Everything else is a refusal with its reason."""
    if problems("decision", decision):
        return False, "invalid_decision"
    now = utc_ms(at)
    if now is None:
        return False, "invalid_time"
    if decision["kind"] != kind:
        return False, "wrong_decision_kind"
    if decision["subject"]["kind"] != subject_kind or decision["subject"]["digest"] != digest(subject):
        return False, "subject_changed"
    if decision["outcome"] != "allow":
        return False, "not_allowed"
    if now < (utc_ms(decision["decided_at"]) or 0):
        return False, "not_yet_valid"
    if now >= (utc_ms(decision["expires_at"]) or 0):
        return False, "decision_expired"
    return True, "allowed"
