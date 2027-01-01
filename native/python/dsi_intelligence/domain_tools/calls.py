"""Builds the question for one calculation (`dsi.domain-call/1`).

Rust reads and checks every field. This side only makes sure that an amount never becomes a binary fraction on the way.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

from ..core.canonical import MAX_SAFE, canonical, digest, sha256
from ..core.errors import fail
from ..core.kit import has_exactly, is_int
from ..core.strict import MAX_DEPTH
from ..core.times import is_utc

Json = dict[str, Any]
CALL = "dsi.domain-call/1"
BOUND_CALL = "dsi.domain-call/2"
MAX_INPUT_BYTES = 4 << 20
MAX_EVIDENCE = 256
_CALL_KEYS = ("schema", "method", "method_version", "as_of", "chain_id", "revision", "numeraire", "max_age_seconds", "evidence", "input_digest", "input")
_NAME = re.compile(r"[A-Za-z0-9._:/-]{1,128}")
_BLOCK = ("position", "hash")


def identifier(value: Any) -> bool:
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def hex_token(value: Any, length: int) -> bool:
    return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)


def _text(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        fail("usage", "input_malformed", "text must be UTF-8")
    return value


def _exact(value: Any, depth: int, *, convert: bool) -> Any:
    if depth > MAX_DEPTH:
        fail("usage", "nested_too_deep")
    if isinstance(value, str):
        return _text(value)
    if value is None or isinstance(value, bool):
        return value
    if type(value) is int:
        return value if abs(value) <= MAX_SAFE else fail("usage", "number_not_exact", "a large integer has to be text")
    if convert and isinstance(value, Decimal):
        if not value.is_finite():
            fail("usage", "number_not_exact", "a number has to be finite")
        if not value:
            return "0"
        if abs(value.adjusted()) > MAX_INPUT_BYTES or len(value.as_tuple().digits) > MAX_INPUT_BYTES:
            fail("usage", "input_too_large")
        # normalize() would round to the precision of the caller's context.
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if convert and isinstance(value, Fraction):
        try:
            return str(value)
        except ValueError:
            fail("usage", "input_too_large")
    if isinstance(value, Mapping if convert else dict):
        if not all(isinstance(k, str) for k in value):
            fail("usage", "input_malformed", "every name has to be text")
        return {_text(k): _exact(v, depth + 1, convert=convert) for k, v in value.items()}
    if isinstance(value, list) or (convert and isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray))):
        return [_exact(v, depth + 1, convert=convert) for v in value]
    fail("usage", "number_not_exact")


def exact(value: Any) -> Any:
    """The same value with every Decimal and Fraction as exact text. A float is refused, also when it looks like a whole number.

    An int stays a JSON number, which is right for a count or a time. An amount that a method reads as text has to be a str.
    """
    return _exact(value, 0, convert=True)


def exact_json(value: Any) -> Any:
    """Snapshot a wire value without coercing types, floats or precision."""
    return _exact(value, 0, convert=False)


@dataclass(frozen=True, kw_only=True)
class Evidence:
    """One thing that the input was taken from: its digest and times, and never a link or its text.

    `finality` is `final`, `not_final` or `unknown`, and belongs to a block. With `basis="assumed"` the result is a scenario.
    """

    id: str
    digest: str
    observed_at: str
    known_at: str
    basis: str = "observed"
    chain_id: str | None = None
    position: int | None = None
    block_hash: str | None = None
    finality: str | None = None
    deployment_id: str | None = None

    def to_json(self) -> Json:
        if (self.position is None) != (self.block_hash is None):
            fail("usage", "evidence_malformed", "a block has a position and a hash")
        block = None if self.position is None else {"position": self.position, "hash": self.block_hash}
        return {
            "id": self.id,
            "digest": self.digest,
            "basis": self.basis,
            "chain_id": self.chain_id,
            "block": block,
            "finality": self.finality,
            "observed_at": self.observed_at,
            "known_at": self.known_at,
            **({} if self.deployment_id is None else {"deployment_id": self.deployment_id}),
        }


@dataclass(frozen=True, kw_only=True)
class Deployment:
    """A deployment and the exact observed block and evidence entry that anchors it."""

    id: str
    chain_id: str
    position: int
    block_hash: str
    evidence_digest: str

    def to_json(self) -> Json:
        return {
            "id": self.id,
            "chain_id": self.chain_id,
            "block": {"position": self.position, "hash": self.block_hash},
            "evidence_digest": self.evidence_digest,
        }


@dataclass(frozen=True, kw_only=True)
class Binding:
    """The expected method units and engine identity, with deployment when the calculation has one."""

    units: str
    engine_version: str
    engine_digest: str
    deployment: Deployment | None = None

    def to_json(self) -> Json:
        return {
            "units": self.units,
            "engine": {"version": self.engine_version, "digest": self.engine_digest},
            "deployment": None if self.deployment is None else self.deployment.to_json(),
        }


def _block(value: Any) -> bool:
    return has_exactly(value, _BLOCK) and is_int(value["position"], 0) and identifier(value["hash"])


def _evidence(value: Any, *, bound: bool) -> bool:
    keys = ("id", "digest", "basis", "chain_id", "block", "finality", "observed_at", "known_at")
    if isinstance(value, dict) and "deployment_id" in value:
        if not bound or not identifier(value["deployment_id"]):
            return False
        keys += ("deployment_id",)
    if not has_exactly(value, keys) or not identifier(value["id"]) or not hex_token(value["digest"], 64):
        return False
    chain, block, finality = value["chain_id"], value["block"], value["finality"]
    return (
        value["basis"] in ("observed", "assumed")
        and is_utc(value["observed_at"])
        and is_utc(value["known_at"])
        and (chain is None or identifier(chain))
        and ((block is None and finality is None) or (_block(block) and finality in ("final", "not_final", "unknown")))
    )


def _bound(value: Any) -> bool:
    if not has_exactly(value, ("units", "engine", "deployment")) or not isinstance(value["units"], str) or not value["units"].strip():
        return False
    engine, deployment = value["engine"], value["deployment"]
    if not has_exactly(engine, ("version", "digest")) or not identifier(engine["version"]) or not hex_token(engine["digest"], 64):
        return False
    return deployment is None or (
        has_exactly(deployment, ("id", "chain_id", "block", "evidence_digest"))
        and identifier(deployment["id"])
        and identifier(deployment["chain_id"])
        and _block(deployment["block"])
        and hex_token(deployment["evidence_digest"], 64)
    )


def checked_call(value: Any) -> Json:
    """Validates and snapshots the request envelope. Method-specific rules remain in Rust."""
    if not isinstance(value, dict):
        fail("usage", "call_malformed")
    schema = value.get("schema")
    if schema not in (CALL, BOUND_CALL):
        fail("usage", "call_schema_unknown")
    if not has_exactly(value, (*_CALL_KEYS, "binding") if schema == BOUND_CALL else _CALL_KEYS):
        fail("usage", "call_malformed")
    if not identifier(value["method"]) or not identifier(value["method_version"]) or not isinstance(value["input"], dict):
        fail("usage", "call_malformed")
    if not hex_token(value["revision"], 40) or not is_utc(value["as_of"]):
        fail("usage", "call_malformed")
    if not is_int(value["max_age_seconds"], 0) or value["max_age_seconds"] > 2**32 - 1:
        fail("usage", "call_malformed")
    if any(value[key] is not None and not identifier(value[key]) for key in ("chain_id", "numeraire")):
        fail("usage", "call_malformed")
    observations = value["evidence"]
    if not isinstance(observations, list) or not 1 <= len(observations) <= MAX_EVIDENCE:
        fail("usage", "evidence_malformed")
    if not all(_evidence(e, bound=schema == BOUND_CALL) for e in observations):
        fail("usage", "evidence_malformed")
    if schema == BOUND_CALL and not _bound(value["binding"]):
        fail("usage", "binding_malformed")
    question = exact_json(value)
    raw = canonical(question["input"]).encode()
    if len(raw) > MAX_INPUT_BYTES:
        fail("usage", "input_too_large")
    if sha256(raw) != question["input_digest"]:
        fail("drift", "input_digest_mismatch")
    return question


#: The version of a method whose answer this client knows, where it is not the first one.
_VERSIONS = {"assurance.claim": "2"}


def domain_call(
    method: str,
    input: Mapping[str, Any],
    *,
    as_of: str,
    revision: str,
    evidence: Sequence[Evidence],
    max_age_seconds: int,
    chain_id: str | None = None,
    numeraire: str | None = None,
    method_version: str | None = None,
    binding: Binding | None = None,
) -> Json:
    """One question. `as_of` is a parameter, because nothing in here looks at a clock."""
    if not identifier(method) or not isinstance(input, Mapping):
        fail("usage", "call_malformed")
    if not isinstance(evidence, Sequence) or not 1 <= len(evidence) <= MAX_EVIDENCE or not all(isinstance(e, Evidence) for e in evidence):
        fail("usage", "evidence_malformed")
    if binding is not None and not isinstance(binding, Binding):
        fail("usage", "binding_malformed")
    given = exact(input)
    version = _VERSIONS.get(method, "1") if method_version is None else method_version
    question = {
        "schema": CALL if binding is None else BOUND_CALL,
        "method": method,
        "method_version": version,
        "as_of": as_of,
        "chain_id": chain_id,
        "revision": revision,
        "numeraire": numeraire,
        "max_age_seconds": max_age_seconds,
        "evidence": [e.to_json() for e in evidence],
        "input_digest": digest(given),
        "input": given,
    }
    if binding is not None:
        question["binding"] = binding.to_json()
    return checked_call(question)
