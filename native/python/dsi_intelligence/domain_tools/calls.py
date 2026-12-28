"""Builds the question for one calculation (`dsi.domain-call/1`).

Rust reads and checks every field. This side only makes sure that an amount never becomes a binary fraction on the way.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

from ..core.canonical import MAX_SAFE, digest
from ..core.errors import fail

Json = dict[str, Any]
CALL = "dsi.domain-call/1"


def exact(value: Any) -> Any:
    """The same value with every Decimal and Fraction as exact text. A float is refused, also when it looks like a whole number.

    An int stays a JSON number, which is right for a count or a time. An amount that a method reads as text has to be a str.
    """
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        return value if abs(value) <= MAX_SAFE else fail("usage", "number_not_exact", "a large integer has to be text")
    if isinstance(value, Decimal):
        if not value.is_finite():
            fail("usage", "number_not_exact", "a number has to be finite")
        # normalize() would round to the precision of the caller's context.
        text = format(value, "f")
        return (text.rstrip("0").rstrip(".") if "." in text else text) if value else "0"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            fail("usage", "input_malformed", "every name has to be text")
        return {k: exact(v) for k, v in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return [exact(v) for v in value]
    return fail("usage", "number_not_exact", f"a {type(value).__name__} is not exact")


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

    def to_json(self) -> Json:
        if (self.position is None) != (self.block_hash is None):
            fail("usage", "evidence_malformed", "a block has a position and a hash")
        block = None if self.position is None else {"position": self.position, "hash": self.block_hash}
        return {
            "id": self.id, "digest": self.digest, "basis": self.basis, "chain_id": self.chain_id, "block": block, "finality": self.finality,
            "observed_at": self.observed_at, "known_at": self.known_at,
        }


#: The version of a method whose answer this client knows, where it is not the first one.
_VERSIONS = {"assurance.claim": "2"}


def domain_call(
    method: str, input: Mapping[str, Any], *, as_of: str, revision: str, evidence: Sequence[Evidence], max_age_seconds: int, chain_id: str | None = None,
    numeraire: str | None = None, method_version: str | None = None,
) -> Json:
    """One question. `as_of` is a parameter, because nothing in here looks at a clock."""
    given, version = exact(input), method_version or _VERSIONS.get(method, "1")
    return {
        "schema": CALL, "method": method, "method_version": version, "as_of": as_of, "chain_id": chain_id, "revision": revision, "numeraire": numeraire,
        "max_age_seconds": max_age_seconds, "evidence": [e.to_json() for e in evidence], "input_digest": digest(given), "input": given,
    }
