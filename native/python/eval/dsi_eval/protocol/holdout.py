"""Registry of private holdout cases.

The repository stores random opaque ids and keyed commitments only. Prompts, answers, family names and the key
stay with the custodian, outside Git and outside any retrieval environment.

The commitment is an HMAC, not a plain hash: many answers have few possible values, and an unkeyed hash of one
can be found by guessing.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Mapping
from typing import Any

from ..core.canonical import canonical
from ..core.times import utc_ms
from .values import MISSING, exactly, is_list, own, show, text

REGISTRY_SCHEMA = "dsi.holdout-registry/2"
KINDS: dict[str, tuple[str, ...]] = {
    "engineering": ("routine-bug", "multi-file-feature", "comprehension", "security"),
    "protocol": ("protocol-research",),
    "quant": ("domain-calculation",),
    "chain": ("chain-reconstruction",),
}
REGISTRY_KEYS = ("closed_at", "custodian_role", "entries", "implementation_role", "notice", "schema", "status")
ENTRY_KEYS = ("category", "commitment", "family", "fingerprint", "id", "kind", "mandatory", "registered_at", "status")
_BOUND = ("id", "category", "kind", "mandatory", "family", "fingerprint", "registered_at")

_IDENTITY = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_CASE_ID = re.compile(r"ho-[0-9a-f]{24}")
_FAMILY = re.compile(r"fam-[0-9a-f]{24}")
_MAC = re.compile(r"hmac-sha256:[0-9a-f]{64}")


def _matches(form: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and form.fullmatch(value) is not None


def is_identity(value: Any) -> bool:
    """Identities are compared exactly, so only one spelling of a name is accepted."""
    return _matches(_IDENTITY, value)


def _mac(key: bytes, label: str, value: Any) -> str:
    return "hmac-sha256:" + hmac.new(key, f"{label}\0{canonical(value)}".encode(), hashlib.sha256).hexdigest()


def _check_key(key: Any) -> None:
    if not isinstance(key, bytes | bytearray) or len(key) < 32:
        raise TypeError("the custodian key needs at least 32 bytes")


def _commitment(key: bytes, entry: Mapping[str, Any], material: Any) -> str:
    return _mac(key, "commitment", {**{k: entry[k] for k in _BOUND}, "material": material})


def commit(material: Mapping[str, Any], *, key: bytes, category: str, kind: str, mandatory: bool, registered_at: str) -> dict[str, Any]:
    """Custodian side. `material` is the private {task, answer, family}.

    The family is published only as a keyed code, which is equal for cases of one root cause.
    """
    _check_key(key)
    family = own(material, "family")
    if not text(family):
        raise TypeError("private material needs a family")
    entry = {
        "id": f"ho-{secrets.token_hex(12)}",
        "category": category,
        "kind": kind,
        "mandatory": mandatory,
        "family": "fam-" + _mac(key, "family", family).removeprefix("hmac-sha256:")[:24],
        "fingerprint": _mac(key, "fingerprint", material),
        "registered_at": registered_at,
        "status": "sealed",
    }
    return {**entry, "commitment": _commitment(key, entry, material)}


def opens(entry: Mapping[str, Any], material: Any, key: bytes) -> bool:
    """Custodian side: does this private case, with these labels, match what was registered before the run?"""
    _check_key(key)
    return hmac.compare_digest(_commitment(key, entry, material).encode(), str(entry["commitment"]).encode())


def _head_problems(registry: Mapping[str, Any]) -> list[str]:
    found = []
    active, entries, custodian = registry["status"] == "active", registry["entries"], registry["custodian_role"]
    if registry["status"] not in ("awaiting_custodian", "active", "retired"):
        found.append("status")
    if not isinstance(registry["notice"], str):
        found.append("notice")
    if not is_identity(registry["implementation_role"]):
        found.append("implementation_role")
    if (entries or active) and (not is_identity(custodian) or custodian == registry["implementation_role"]):
        found.append("custodian_not_independent")
    if active and not entries:
        found.append("active_without_entries")
    closed = registry["closed_at"]
    if utc_ms(closed) is None and (active or closed is not None):
        found.append("closed_at")
    return found


def _entry_problems(entry: Mapping[str, Any], seen: dict[str, set[str]], closed: int | None) -> list[str]:
    found = []
    if not _matches(_CASE_ID, entry["id"]):
        found.append("id_not_opaque")
    if not _matches(_FAMILY, entry["family"]):
        found.append("family_not_opaque")
    found += [k for k in ("commitment", "fingerprint") if not _matches(_MAC, entry[k])]
    for field, before in seen.items():
        value = show(entry[field])
        if value in before:
            found.append(f"duplicate_{field}")
        before.add(value)
    kinds = own(KINDS, entry["category"])
    if kinds is MISSING or entry["kind"] not in kinds:
        found.append("kind")
    if not isinstance(entry["mandatory"], bool):
        found.append("mandatory")
    if entry["status"] not in ("sealed", "used", "burned"):
        found.append("entry_status")
    at = utc_ms(entry["registered_at"])
    if at is None or (closed is not None and at > closed):
        found.append("registered_at")
    return found


def registry_problems(registry: Any) -> list[str]:
    """Empty when the registry is well formed and opaque."""
    if own(registry, "schema") != REGISTRY_SCHEMA:
        return ["schema"]
    if not exactly(registry, REGISTRY_KEYS):
        return ["registry_fields"]
    if not is_list(registry["entries"]):
        return ["entries"]
    found = _head_problems(registry)
    seen: dict[str, set[str]] = {"id": set(), "commitment": set(), "fingerprint": set()}
    closed = utc_ms(registry["closed_at"])
    for i, entry in enumerate(registry["entries"]):
        # Anything beyond the allowed fields could describe the private case.
        if not exactly(entry, ENTRY_KEYS):
            found.append(f"fields_not_opaque:{i}")
            continue
        found += [f"{problem}:{i}" for problem in _entry_problems(entry, seen, closed)]
    return found
