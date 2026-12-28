"""Fresh cases: nobody can know them before the candidate is frozen, and nobody can choose them after seeing it.

    1. The custodian draws a secret and publishes `commit_secret()`.
    2. The candidate is frozen. Its digest is published.
    3. `case_seed()` mixes the secret with that digest. The custodian makes the cases from the seed.
    4. After the run the secret is revealed, and `reveal_problems()` lets anybody make the cases again.

The generators are public, so such cases test new numbers and names in known forms. They do not replace cases that an
independent author wrote. A set is spent as soon as its cases or answers were shown, also when the result was good.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, is_digest, seal, sealed
from ..core.times import utc_ms
from ..protocol.holdout import is_identity
from ..protocol.values import among, exactly, in_order, is_list, own, text

Json = dict[str, Any]
COMMITMENT = "dsi.seed-commitment/1"
STATES = ("development", "sealed", "spent")


def _check(secret: Any) -> None:
    if not isinstance(secret, bytes | bytearray) or len(secret) < 32:
        raise TypeError("the secret needs at least 32 bytes")


def _mac(secret: bytes, *parts: str) -> str:
    return hmac.new(secret, "\0".join(("dsi-fresh/1", *parts)).encode(), hashlib.sha256).hexdigest()


def commit_secret(secret: bytes, *, purpose: str, custodian: str, at: str) -> Json:
    _check(secret)
    if not text(purpose) or not is_identity(custodian) or utc_ms(at) is None:
        raise TypeError("commitment")
    return seal({"schema": COMMITMENT, "purpose": purpose, "custodian": custodian, "committed_at": at, "commitment": _mac(secret, "commitment", purpose)})


def case_seed(secret: bytes, *, purpose: str, candidate_digest: str) -> str:
    _check(secret)
    if not text(purpose) or not is_digest(candidate_digest):
        raise TypeError("seed")
    return _mac(secret, "seed", purpose, candidate_digest)


def reveal_problems(commitment: Any, *, secret: Any, seed: Any, candidate_digest: Any, frozen_at: Any, measured_from: Any, builders: Any) -> list[str]:
    """Empty when the seed of a run follows from a secret that was fixed before this candidate."""
    if not sealed(commitment) or commitment.get("schema") != COMMITMENT:
        return ["commitment_missing"]
    if not isinstance(secret, bytes | bytearray) or len(secret) < 32 or not is_digest(candidate_digest):
        return ["not_revealed"]
    found, purpose = [], commitment["purpose"]
    if not hmac.compare_digest(_mac(secret, "commitment", purpose), str(commitment["commitment"])):
        found.append("other_secret")
    if seed != case_seed(secret, purpose=purpose, candidate_digest=candidate_digest):
        found.append("other_seed")
    committed, frozen, start = (utc_ms(x) for x in (commitment["committed_at"], frozen_at, measured_from))
    if committed is None or frozen is None or start is None or not committed < frozen < start:
        found.append("not_committed_before_the_candidate")
    if not is_list(builders) or not builders or commitment["custodian"] in builders:
        found.append("custodian_not_independent")
    return found


_SET = ("id", "state", "cases", "families", "digest", "reason")


def ledger_problems(ledger: Any, current: Mapping[str, str]) -> list[str]:
    """The known case sets. `current` holds the digests that the checkout gives now: a kept set must not change silently."""
    rows = own(ledger, "sets")
    if own(ledger, "schema") != "dsi.case-sets/1" or not is_list(rows):
        return ["structure"]
    found = []
    for row in rows:
        if not exactly(row, _SET) or not among(row["state"], STATES) or not is_digest(row["digest"]) or not text(row["reason"]):
            found.append("set")
        elif row["id"] in current and current[row["id"]] != row["digest"]:
            found.append(f"set_changed:{row['id']}")
    names = [own(row, "id") for row in rows]
    found += ["duplicate_set"] if len(set(map(str, names))) != len(names) else []
    return found + [f"set_missing:{name}" for name in in_order(current) if name not in names]


def may_qualify(ledger: Json, set_digest: Any) -> str | None:
    """None when this set may support a qualification, else why not. An unknown set is refused."""
    row = next((r for r in ledger["sets"] if r["digest"] == set_digest), None)
    return "set_not_registered" if row is None else None if row["state"] == "sealed" else f"set_{row['state']}"


def spend(ledger: Json, name: str, reason: str) -> Json:
    """After a run every set is spent. There is no way back."""
    if not text(reason) or name not in [r["id"] for r in ledger["sets"]]:
        raise TypeError("set")
    return {**ledger, "sets": [{**r, "state": "spent", "reason": reason} if r["id"] == name else r for r in ledger["sets"]]}


def cases_digest(cases: Sequence[Mapping[str, Any]]) -> str:
    """Identifies registered cases by id, family, capability and content."""
    return digest(sorted([c["id"], c["family"], c["capability"], c["content_digest"]] for c in cases))
