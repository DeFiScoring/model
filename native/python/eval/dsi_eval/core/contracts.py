"""The six shared contracts: the JSON schemas of `contracts/schemas/` plus the rules that a schema cannot say."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import lru_cache
from typing import Any

from .canonical import digest, loads, order
from .errors import ROOT, DsiError, fail
from .schema import Schemas
from .times import contract_ms

CONTRACTS = ("task", "evidence", "citation", "permission", "decision", "receipt")
TERMINAL_STATES = ("verified", "rejected", "expired")
_PERIOD = {"decision": ("decided_at", "expires_at"), "permission": ("requested_at", "expires_at"), "receipt": ("started_at", "finished_at"), "task": ("created_at", "updated_at")}


@lru_cache(maxsize=1)
def _schemas() -> Schemas:
    found = Schemas()
    for name in ("common", *CONTRACTS):
        found.add(name, loads((ROOT / "contracts" / "schemas" / f"{name}.v1.schema.json").read_bytes()))
    return found


@lru_cache(maxsize=1)
def roles() -> dict[str, tuple[str, ...]]:
    """All roles, the service roles and the specialists, from `common.v1`."""
    defs = loads((ROOT / "contracts" / "schemas" / "common.v1.schema.json").read_bytes())["$defs"]
    every, service = tuple(defs["role"]["enum"]), tuple(defs["service_role"]["enum"])
    return {"all": every, "service": service, "specialist": tuple(r for r in every if r != "human-owner" and r not in service)}


def _citation(c: Any) -> Iterator[str]:
    if c["kind"] == "git" and c["end_line"] < c["start_line"]:
        yield "line_range_reversed"
    if c["kind"] == "git" and c["end_byte"] <= c["start_byte"]:
        yield "byte_range_empty"
    if c["kind"] == "document" and "end_char" in c["locator"] and c["locator"]["end_char"] <= c["locator"]["start_char"]:
        yield "char_range_empty"


def _evidence(e: Any) -> Iterator[str]:
    if e["kind"] == "model-output" and e["trust"] not in ("untrusted", "unreviewed"):
        yield "model_output_cannot_be_trusted"
    if e["produced_by"]["kind"] == "model" and e["trust"] in ("deterministic", "reviewed"):
        yield "model_cannot_vouch_for_itself"
    if e["admission"] == "admitted" and e["trust"] == "untrusted":
        yield "untrusted_evidence_admitted"
    if e["admission"] == "admitted" and not e["citations"] and not e["parents"]:
        yield "admitted_without_provenance"
    if e["id"] in e["parents"]:
        yield "evidence_is_its_own_parent"
    for c in e["citations"]:
        yield from _citation(c)


def _task(t: Any) -> Iterator[str]:
    ended = t["state"] in TERMINAL_STATES
    if t["mode"] == "read-only" and t["scope"]["write"]:
        yield "read_only_task_has_write_scope"
    if t["mode"] == "read-only" and t["lease"]:
        yield "read_only_task_has_lease"
    if t["mode"] == "write" and t["state"] != "proposed" and not t["scope"]["write"]:
        yield "write_task_without_write_scope"
    if t["mode"] == "write" and t["state"] in ("leased", "running") and not t["lease"]:
        yield "writer_without_lease"
    if ended != (t["terminal_reason"] is not None):
        yield "terminal_reason_mismatch"
    if ended and t["lease"]:
        yield "terminal_task_holds_lease"
    if t["parent"] == t["id"] or t["id"] in t["depends_on"]:
        yield "task_depends_on_itself"


def _decision(d: Any) -> Iterator[str]:
    if d["kind"] == "human-approval" and d["decided_by"]["kind"] != "human":
        yield "approval_not_by_human"
    if d["kind"] == "permission" and d["decided_by"]["kind"] == "model":
        yield "permission_decided_by_model"
    if d["kind"] == "permission" and d["policy_digest"] is None:
        yield "permission_without_policy"


def _receipt(r: Any) -> Iterator[str]:
    counts = dict.fromkeys(("passed", "failed", "skipped", "not_run"), 0)
    ids: set[str] = set()
    blocked = False
    for c in r["checks"]:
        counts[c["outcome"]] += 1
        if c["id"] in ids:
            yield "duplicate_check_id"
        ids.add(c["id"])
        blocked |= c["required"] and c["outcome"] in ("skipped", "not_run")
        if c["outcome"] == "passed" and c["exit_code"] not in (None, 0):
            yield "passed_check_with_nonzero_exit"
    if any(counts[k] != r["counts"][k] for k in counts):
        yield "counts_do_not_match_checks"
    if r["result"] != ("failed" if counts["failed"] else "incomplete" if blocked or not counts["passed"] else "passed"):
        yield "result_does_not_follow_from_checks"
    if r["independent"] and r["author"]["id"] == r["verifier"]["id"]:
        yield "verifier_is_author"


_RULES: dict[str, Callable[[Any], Iterable[str]]] = {
    "citation": _citation,
    "evidence": _evidence,
    "task": _task,
    "decision": _decision,
    "receipt": _receipt,
    "permission": lambda _: (),
}


def _dates(value: Any) -> Iterator[str]:
    if isinstance(value, list | tuple):
        for v in value:
            yield from _dates(v)
    elif isinstance(value, Mapping):
        for k, v in value.items():
            if (k == "at" or k.endswith("_at")) and isinstance(v, str):
                if contract_ms(v) is None:
                    yield "impossible_date"
            else:
                yield from _dates(v)


def problems(name: str, value: Any) -> list[str]:
    """Sorted problems, empty when valid. They name places and rules, never a value."""
    if name not in CONTRACTS:
        fail("usage", "unknown_contract")
    broken = {f"schema:{at or '/'}:{keyword}" for at, keyword in _schemas().errors(name, value)}
    if broken:
        return sorted(broken, key=order)
    found = {*_dates(value), *_RULES[name](value)}
    if name in _PERIOD:
        start, end = (contract_ms(value[k]) for k in _PERIOD[name])
        if start is not None and end is not None and end < start:
            found.add("time_range_reversed")
    return sorted((f"rule:{f}" for f in found), key=order)


def assert_contract(name: str, value: Any) -> Any:
    found = problems(name, value)
    if found:
        raise DsiError("usage", f"invalid_{name}", ", ".join(found[:8]))
    return value


def decision_allows(decision: Any, *, kind: str, subject_kind: str, subject: Any, at: str) -> tuple[bool, str]:
    """Whether a decision has the right form and covers this subject now.

    This is not a proof of who decided. Rust owns signatures, revocation and the ledger (#114).
    """
    if problems("decision", decision):
        return False, "invalid_decision"
    now = contract_ms(at)
    if now is None:
        return False, "invalid_time"
    if decision["kind"] != kind:
        return False, "wrong_decision_kind"
    if decision["subject"]["kind"] != subject_kind or decision["subject"]["digest"] != digest(subject):
        return False, "subject_changed"
    if decision["outcome"] != "allow":
        return False, "not_allowed"
    start, end = contract_ms(decision["decided_at"]), contract_ms(decision["expires_at"])
    if start is None or end is None or now < start:
        return False, "not_yet_valid"
    if now >= end:
        return False, "decision_expired"
    return True, "allowed"


_PLAIN = re.compile(r"(?!/)(?!.*(?:^|/)\.{1,2}(?:/|\Z))(?!.*//)[^\x00-\x1f\x7f\u2028\u2029\\]+\Z")


def in_scope(path: Any, scopes: Iterable[str]) -> bool:
    """An exact path, or a prefix that ends in "/". A path with a dot segment is in no scope."""
    return isinstance(path, str) and _PLAIN.match(path) is not None and any(path.startswith(s) if s.endswith("/") else path == s for s in scopes)
