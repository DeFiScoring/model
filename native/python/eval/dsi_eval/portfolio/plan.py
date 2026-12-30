"""What is fixed before a run: the candidate, the arms, one budget for all of them, the cases and the people.

A plan is sealed before the first answer. `plan_problems` refuses a comparison that could not be fair, whatever its result.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, is_digest, seal, sealed
from ..core.times import utc_ms
from ..protocol.holdout import is_identity
from ..protocol.values import among, exactly, in_order, is_count, is_list, is_number, own, show, text
from .capabilities import METRICS, capability_of, register_digest, register_problems

Json = dict[str, Any]
SCHEMA = "dsi.portfolio-plan/2"
LEGACY_SCHEMA = "dsi.portfolio-plan/1"
#: Everything that changes an answer. A part that does not exist is {"none": "why"} and never left out.
IDENTITY = ("weights", "adapter", "tokenizer", "template", "quantization", "runtime", "profile", "prompt", "tools", "corpus", "policy")
#: From simple to complex. A more complex arm has to beat every simpler one.
ARM_KINDS = ("deterministic", "retrieval", "single-model", "routed-specialists", "adapted-model")
WITH_MODEL = ("single-model", "routed-specialists", "adapted-model")
BUDGET = ("max_calls", "max_tokens", "max_ms", "context_tokens", "max_cost_usd")
PARTIES = ("builders", "operator", "evaluator", "custodian")
FIELDS = (
    "schema", "capability", "register_digest", "arms", "budget", "cases", "split", "seed_commitment", "repeats", "bootstrap_seed", "parties", "registered_at", "digest",
)  # fmt: skip
_ARM = ("id", "kind", "identity", "frozen_at", "rights")
_CASE = ("id", "family", "capability", "content_digest", "answerable", "conditions")
_TASK_FIELDS = ("task_kind", "specialist_role")
_TASK_KIND = re.compile(r"[a-z][a-z0-9_]{0,63}")
_VAGUE = re.compile("latest|main|head|default|unknown", re.IGNORECASE)


def identity_problems(identity: Any, *, model: bool = True) -> list[str]:
    """Exact parts only. An alias such as "latest" names no artifact, and an arm with a model needs its weights."""
    if not isinstance(identity, Mapping):
        return ["identity_missing"]
    found = [f"identity_missing:{k}" for k in IDENTITY if k not in identity] + [f"identity_unknown:{show(k)}" for k in identity if k not in IDENTITY]
    for name in IDENTITY:
        part = identity.get(name)
        absent = exactly(part, ("none",)) and text(own(part, "none"))
        exact_part = exactly(part, ("id", "digest")) and text(own(part, "id")) and not _VAGUE.fullmatch(own(part, "id")) and is_digest(own(part, "digest"))
        if name in identity and not absent and not exact_part:
            found.append(f"identity_not_exact:{name}")
        if absent and model and name in ("weights", "tokenizer", "template", "quantization", "runtime"):
            found.append(f"identity_missing:{name}")
    return found


def rights_problems(rights: Any, now: Any) -> list[str]:
    """The reviewed terms of the artifact, for evaluation. Unknown is a refusal, and a right ends."""
    if not exactly(rights, ("licence", "reviewed_by", "purposes", "expires_at", "revoked_at")):
        return ["rights_missing"]
    at, ends = utc_ms(now), utc_ms(rights["expires_at"])
    broken = {
        "licence_unknown": not text(rights["licence"]) or rights["licence"].lower() in ("unknown", "none", "unreviewed"),
        "licence_not_reviewed": not is_identity(rights["reviewed_by"]),
        "right_missing:evaluate": not is_list(rights["purposes"]) or not among("evaluate", rights["purposes"]),
        "rights_expired": at is None or ends is None or ends <= at,
        "rights_revoked": rights["revoked_at"] is not None,
    }
    return [code for code, is_broken in broken.items() if is_broken]


def _budget_problems(budget: Any) -> list[str]:
    if not exactly(budget, BUDGET):
        return ["budget_fields"]
    whole, cost = all(is_count(budget[k], 1) for k in BUDGET[:-1]), budget["max_cost_usd"]
    return [] if whole and is_number(cost) and cost >= 0 else ["budget_invalid"]


def _arm_problems(arms: Any, registered: int) -> list[str]:
    if not is_list(arms) or not all(exactly(a, _ARM) and text(a["id"]) and among(a["kind"], ARM_KINDS) for a in arms):
        return ["arms"]
    found = [f"{p}@{a['id']}" for a in arms for p in identity_problems(a["identity"], model=a["kind"] in WITH_MODEL)]
    kinds = [a["kind"] for a in arms]
    if len({a["id"] for a in arms}) != len(arms):
        found.append("duplicate_arm")
    if "deterministic" not in kinds:
        found.append("control_missing:deterministic")
    if among("routed-specialists", kinds) or among("adapted-model", kinds):
        found += [] if "single-model" in kinds else ["control_missing:single-model"]
    if len({digest(a["identity"]) for a in arms}) != len(arms):
        found.append("arms_are_the_same")
    for a in arms:
        frozen = utc_ms(a["frozen_at"])
        if frozen is None or frozen > registered:
            found.append(f"not_frozen_before_registration@{a['id']}")
    return found


def _case_problems(cases: Any, capability: Json) -> list[str]:
    if not is_list(cases) or not cases:
        return ["no_cases"]
    if not all(exactly(c, _CASE) and all(map(text, (c["id"], c["family"]))) and is_digest(c["content_digest"]) and isinstance(c["answerable"], bool) for c in cases):
        return ["case"]
    if not all(is_list(c["conditions"]) and all(map(text, c["conditions"])) for c in cases):
        return ["case"]
    found = []
    if len({c["id"] for c in cases}) != len(cases):
        found.append("duplicate_case")
    # The same content under two names would count twice.
    if len({c["content_digest"] for c in cases}) != len(cases):
        found.append("repeated_content")
    if any(c["capability"] != capability["id"] for c in cases):
        found.append("case_for_other_capability")
    if any(c["answerable"] == ("unanswerable" in c["conditions"]) for c in cases):
        found.append("condition_unanswerable")
    seen = {x for c in cases for x in c["conditions"]}
    return found + [f"condition_missing:{x}" for x in capability["must_include"] if x not in seen]


def _party_problems(parties: Any) -> list[str]:
    if not exactly(parties, PARTIES) or not is_list(parties["builders"]) or not parties["builders"]:
        return ["parties"]
    everyone = [*parties["builders"], *(parties[k] for k in PARTIES[1:])]
    if not all(map(is_identity, everyone)):
        return ["parties"]
    return [] if len(set(everyone)) == len(everyone) else ["parties_not_separate"]


def register_plan(body: Mapping[str, Any]) -> Json:
    schema = SCHEMA if any(k in body for k in _TASK_FIELDS) else LEGACY_SCHEMA
    return seal({**body, "schema": schema})


def plan_problems(p: Any, register: Json) -> list[str]:
    """Empty when this plan can give a fair answer to one question about one capability."""
    if register_problems(register):
        return ["register"]
    if not sealed(p) or p.get("schema") not in (SCHEMA, LEGACY_SCHEMA):
        return ["plan_not_sealed"]
    task_bound = p["schema"] == SCHEMA
    if not exactly(p, (*FIELDS, *_TASK_FIELDS) if task_bound else FIELDS):
        return ["plan_fields"]
    capability, registered = capability_of(register, p["capability"]), utc_ms(p["registered_at"])
    if capability is None or capability["judged_by"] != "observations":
        return ["capability"]
    if registered is None:
        return ["time_invalid"]
    found = [] if p["register_digest"] == register_digest(register) else ["criteria_changed"]
    if task_bound and (not isinstance(p["task_kind"], str) or not _TASK_KIND.fullmatch(p["task_kind"]) or p["specialist_role"] not in capability["roles"]):
        found.append("specialist_task")
    found += _budget_problems(p["budget"]) + _party_problems(p["parties"]) + _arm_problems(p["arms"], registered)
    found += _case_problems(p["cases"], capability)
    if p["split"] not in ("development", "heldout"):
        found.append("split")
    if not is_count(p["repeats"], 1):
        found.append("repeats")
    # One run of a model says nothing about the next one.
    elif p["repeats"] < 2 and is_list(p["arms"]) and any(among(own(a, "kind"), WITH_MODEL) for a in p["arms"]):
        found.append("model_needs_repeats")
    if not text(p["bootstrap_seed"]):
        found.append("bootstrap_seed")
    if p["seed_commitment"] is not None and not is_digest(p["seed_commitment"]):
        found.append("seed_commitment")
    return found


def covered(metric: str, cases: Sequence[Json]) -> list[Json]:
    which = METRICS[metric].cases
    return [c for c in cases if which == "all" or c["answerable"] == (which == "answerable")]


def shortfall(p: Json, register: Json) -> list[str]:
    """Which gates cannot be met, seen before anything runs. Such a run may still be useful, but it cannot qualify."""
    capability = capability_of(register, p["capability"])
    found = []
    for gate in capability["gates"] if capability else ():
        n = len({c["family"] for c in covered(gate["metric"], p["cases"])})
        if n < gate["min_families"]:
            found.append(f"too_few_families:{gate['metric']}:{n}/{gate['min_families']}")
    return in_order(found)
