"""Reads and checks the specialist profiles. A profile names its tasks, evidence rules, tools and criteria, and no result."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

from ...assistant.ask import ANSWER_ROLES
from ...core.canonical import digest, loads
from ...core.contracts import SPECIALIST_ROLES
from ...core.errors import fail
from ...core.jsre import js
from ...core.kit import has_exactly, is_int

Json = dict[str, Any]
FILE = Path(__file__).with_name("profiles.v1.json")
#: What a claim of each type needs. guards.py applies these rules.
CLAIM_TYPES: Mapping[str, str] = {
    "source_statement": "It repeats what a cited source says.",
    "chain_state": "It cites finalized chain evidence.",
    "computed_figure": "It cites a result of a deterministic tool.",
    "scenario_result": "It cites a result of a tool and calls it a scenario, a simulation or an estimate.",
    "classification": "It cites a result of a tool and names the family that the tool has given.",
    "reported_finding": "It cites a reviewed source that reports the finding.",
    "disagreement": "It cites at least two sources.",
}
IDENTITY = ("protocol", "version", "chain_id", "deployment")
_FINALITY = ("any", "finalized")
_TOP = ("schema", "status", "note", "profiles")
_KEYS = (
    "id", "version", "title", "role", "answers_as", "router_kind", "purpose", "instructions", "families", "criteria", "out_of_scope")
_FAMILY = ("identity", "claim_types", "required_tools", "optional_tools", "min_origins", "finality", "min_chains")
_ID, _VERSION, _METHOD = js(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"), js(r"^\d+\.\d+\.\d+$"), js(r"^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+$")


def _texts(v: Any, *, empty: bool = True) -> bool:
    return isinstance(v, list) and (empty or bool(v)) and all(isinstance(x, str) and x for x in v) and len(set(v)) == len(v)


def _family_problem(f: Any) -> str | None:
    if not has_exactly(f, _FAMILY):
        return "fields"
    if not _texts(f["identity"]) or any(x not in IDENTITY for x in f["identity"]):
        return "identity"
    if not _texts(f["claim_types"], empty=False) or any(x not in CLAIM_TYPES for x in f["claim_types"]):
        return "claim_types"
    tools = [f["required_tools"], f["optional_tools"]]
    if not all(map(_texts, tools)) or not _texts(tools[0] + tools[1]) or any(not _METHOD.search(x) for x in tools[0] + tools[1]):
        return "tools"
    if not is_int(f["min_origins"], 1) or not is_int(f["min_chains"], 1) or f["finality"] not in _FINALITY:
        return "limits"
    return None


def _problem(p: Any) -> str | None:
    if not has_exactly(p, _KEYS):
        return "fields"
    if not all(isinstance(p[k], str) and p[k] for k in _KEYS[:8]) or not _ID.search(p["id"]) or not _VERSION.search(p["version"]):
        return "identity"
    if p["role"] not in SPECIALIST_ROLES or p["answers_as"] not in ANSWER_ROLES:
        return "role"
    if not isinstance(p["families"], dict) or not p["families"] or any(not _ID.search(k) for k in p["families"]):
        return "families"
    if bad := next(filter(None, map(_family_problem, p["families"].values())), None):
        return bad
    if not isinstance(p["criteria"], list) or not p["criteria"] or not all(has_exactly(c, ("id", "measure", "threshold")) for c in p["criteria"]):
        return "criteria"
    # A threshold written here would be a specialist that sets its own pass mark.
    if any(c["threshold"] is not None for c in p["criteria"]):
        return "own_threshold"
    return None if _texts(p["out_of_scope"], empty=False) else "out_of_scope"


def check_profiles(raw: Any) -> dict[str, Json]:
    """Profile ID -> profile with its digest. Any other field, role, claim type or limit is refused."""
    if not has_exactly(raw, _TOP) or raw["schema"] != "dsi.specialist-profiles.v1" or not isinstance(raw["profiles"], list):
        fail("usage", "bad_specialist_profiles")
    # Nothing in this file can qualify a specialist. That needs a signed decision about one exact model and scope.
    if raw["status"] != "unqualified":
        fail("refused", "profile_cannot_qualify_itself")
    out: dict[str, Json] = {}
    for p in raw["profiles"]:
        if why := _problem(p):
            fail("usage", "bad_specialist_profile", why)
        if p["id"] in out:
            fail("usage", "duplicate_specialist_profile")
        out[p["id"]] = {**p, "digest": digest(p)}
    return out


@cache
def _shipped() -> dict[str, Json]:
    return check_profiles(loads(FILE.read_bytes()))


def profiles() -> dict[str, Json]:
    return dict(_shipped())


def profile(name: str) -> Json:
    if name not in _shipped():
        fail("usage", "unknown_specialist")
    return _shipped()[name]
