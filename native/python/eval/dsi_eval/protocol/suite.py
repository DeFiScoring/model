"""Builds the 100-case development suite from the family definitions.

The build is a pure function of the family code and SUITE_SEED, so a second checkout produces byte-identical files.
"""

from __future__ import annotations

import importlib
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import Any

from ..core.canonical import canonical, digest, indented, same, sha256
from ..core.prng import Rng
from .contamination import case_record, set_digest
from .family import Family, Json, Repair
from .holdout import is_identity
from .notes import ANSWER_NOTE, REPAIR_NOTE
from .values import get, is_list, show

SUITE_ID, SUITE_VERSION, SUITE_SEED = "dsi-dev", "1.0.0", "dsi-dev/1"
ALLOCATION: Mapping[str, int] = MappingProxyType({"engineering": 35, "protocol": 20, "quant": 25, "chain": 20})
ARTIFACTS: Mapping[str, str] = MappingProxyType({"manifest": "benchmark/manifest.v1.json", "tasks": "benchmark/tasks.v1.json"})
_PREFIX = {"engineering": "eng", "protocol": "pro", "quant": "qnt", "chain": "chn"}
_KIND = {"protocol": "protocol-research", "quant": "domain-calculation", "chain": "chain-reconstruction"}
_AUTHOR = "session-03-validation"
_FLAGS = {"split": "development", "synthetic": True, "may_train": False, "may_index": False, "may_retrieve": False, "qualification_eligible": False}


@dataclass(frozen=True)
class Suite:
    """Three documents: what everyone may see (manifest, tasks) and what only the evaluator may see (answers)."""

    manifest: Json
    tasks: Json
    answers: Json


def _load(module: str, name: str) -> Any:
    # The folder is called eval-answers because the readers of the runtime exclude exactly that name.
    # A hyphen cannot stand in an import statement, so the import goes through importlib.
    return getattr(importlib.import_module(f"{__package__}.eval-answers.families.{module}"), name)


def families() -> dict[str, list[Family]]:
    """The families with a computed answer, by category, in the order of the suite."""
    return {category: _load(category, "FAMILIES") for category in ALLOCATION}


def repairs() -> list[Repair]:
    found: list[Repair] = _load("repair", "REPAIRS")
    return found


def _instances(f: Family) -> list[tuple[str, Json]]:
    """Distinct inputs for siblings: two cases of a family never share an instance."""
    found: list[tuple[str, Json]] = []
    seen: set[str] = set()
    for i in range(f.count):
        for salt in range(52):
            seed = f"{SUITE_SEED}:{f.family}:{i}:{salt}"
            instance = f.make(Rng(seed), i)
            key = canonical(instance)
            if key not in seen:
                seen.add(key)
                found.append((seed, instance))
                break
        else:
            raise RuntimeError(f"cannot vary {f.family}")
    return found


class _Builder:
    def __init__(self) -> None:
        self.tasks: list[Json] = []
        self.answers: list[Json] = []
        self.slots: list[Json] = []
        self._count: Counter[str] = Counter()

    def push(self, category: str, f: Family | Repair, task: Json, answer: Json, *, kind: str, difficulty: int, mandatory: bool, as_of: str, seed: str | None, oracle: str) -> None:
        self._count[category] += 1
        case_id = f"{_PREFIX[category]}-{self._count[category]:03d}"
        full_task = {"id": case_id, "category": category, "kind": kind, **task}
        full_answer = {"id": case_id, **answer, "canary": f"dsi-canary-{sha256(f'{SUITE_SEED}:canary:{case_id}')[:24]}"}
        self.tasks.append(full_task)
        self.answers.append(full_answer)
        self.slots.append(
            {
                "id": case_id,
                "category": category,
                "kind": kind,
                "family": f.family,
                "root_cause": f.root_cause,
                "lineage": f"synthetic/{f.family}",
                "difficulty": difficulty,
                "mandatory": mandatory,
                "as_of": as_of,
                "seed": seed,
                "baseline_commit": None,
                "source": "synthetic",
                "oracle_owner": _AUTHOR,
                "oracle": oracle,
                "status": "authored",
                "adjudication": "pending_independent_review",
                "run_status": "unrun",
                "task_digest": digest(full_task),
                "answer_digest": digest(full_answer),
                **_FLAGS,
            }
        )

    def repair(self, f: Repair) -> None:
        self.push(
            "engineering",
            f,
            {"prompt": f"{f.issue}\n\n{REPAIR_NOTE}", "input": {"files": dict(f.files)}, "response": {"files": "object<path, text>"}},
            {"type": "repair", "reference": dict(f.reference), "imports": f.imports, "f2p": dict(f.f2p), "p2p": dict(f.p2p)},
            kind=f.kind,
            difficulty=f.difficulty,
            mandatory=False,
            as_of="2026-04-10T00:00:00Z",
            seed=None,
            oracle="executed fail-to-pass and pass-to-pass tests",
        )

    def computed(self, category: str, f: Family) -> None:
        for i, (seed, instance) in enumerate(_instances(f)):
            expected, second = f.reference(deepcopy(instance)), f.check(deepcopy(instance))
            if not same(expected, second):
                raise RuntimeError(f"oracle disagreement in {f.family}[{i}]")
            self.push(
                category,
                f,
                {"prompt": f"{f.prompt}\n\n{ANSWER_NOTE}", "input": instance, "response": dict(f.format)},
                {"type": "json", "expected": expected},
                kind=f.kind or _KIND[category],
                difficulty=f.difficulty[i],
                mandatory=f.mandatory or f.kind == "security",
                as_of=f.as_of,
                seed=seed,
                oracle="reference and separately written cross-check agree",
            )


@lru_cache(maxsize=1)
def suite() -> Suite:
    """The suite, built once per process. Treat it as read-only and copy it before a change."""
    b = _Builder()
    for repair in repairs():
        b.repair(repair)
    for category, members in families().items():
        for f in members:
            b.computed(category, f)
    head = {"suite": SUITE_ID, "version": SUITE_VERSION}
    manifest = {
        "schema": "dsi.benchmark-manifest/1",
        **head,
        "seed": SUITE_SEED,
        "allocation": dict(ALLOCATION),
        "notice": "Public synthetic development cases. A result on this suite is never blind evidence and cannot qualify any level.",
        "adjudication_roles": {"author": _AUTHOR, "independent_reviewer": None, "owner": None},
        "slots": b.slots,
    }
    return Suite(
        manifest,
        {"schema": "dsi.benchmark-tasks/1", **head, **_FLAGS, "tasks": b.tasks},
        {"schema": "dsi.benchmark-answers/1", **head, **_FLAGS, "answers": b.answers},
    )


def development_records() -> list[Json]:
    """The public cases as the contamination scan sees them."""
    s = suite()
    return [case_record(slot, task) for slot, task in zip(s.manifest["slots"], s.tasks["tasks"], strict=True)]


@lru_cache(maxsize=1)
def development_digest() -> str:
    """Identifies the public suite. Private cases must have been compared with exactly this one."""
    return set_digest(development_records())


def render(document: Any) -> str:
    return indented(document, 1) + "\n"


def _slot_problems(slot: Any, reviewer: Any, author: Any) -> list[str]:
    status, adjudication, owner = (get(slot, k) for k in ("status", "adjudication", "oracle_owner"))
    digests = bool(get(slot, "task_digest")), bool(get(slot, "answer_digest"))
    found = []
    if not owner:
        found.append("oracle_owner_missing")
    if status not in ("empty", "authored", "adjudicated", "retired"):
        found.append("status_invalid")
    if status == "empty" and (get(slot, "run_status") != "unrun" or any(digests)):
        found.append("empty_slot_not_unrun")
    if status != "empty" and not all(digests):
        found.append("digest_missing")
    if adjudication not in ("pending_independent_review", "agreed", "disputed"):
        found.append("adjudication_invalid")
    if (status == "adjudicated") != (adjudication == "agreed"):
        found.append("adjudication_mismatch")
    if (status == "adjudicated" or adjudication == "agreed") and (not is_identity(reviewer) or reviewer in (author, owner)):
        found.append("adjudicated_without_reviewer")
    if get(slot, "split") != "development" or get(slot, "qualification_eligible") is not False:
        found.append("development_marked_eligible")
    if get(slot, "category") not in tuple(ALLOCATION):
        found.append("category_unknown")
    return found


def manifest_problems(manifest: Any) -> list[str]:
    """Structural rules for a manifest: allocation, ownership, status and honesty of empty slots."""
    slots, people = get(manifest, "slots"), get(manifest, "adjudication_roles")
    if not is_list(slots) or not isinstance(people, Mapping):
        return ["structure"]
    found, ids = [], set()
    if not same(get(manifest, "allocation"), dict(ALLOCATION)):
        found.append("allocation_changed")
    for slot in slots:
        case_id = show(get(slot, "id"))
        if case_id in ids:
            found.append(f"duplicate_slot:{case_id}")
        ids.add(case_id)
        found += [f"{problem}:{case_id}" for problem in _slot_problems(slot, people.get("independent_reviewer"), people.get("author"))]
    for category, wanted in ALLOCATION.items():
        count = sum(get(s, "category") == category for s in slots)
        if count != wanted:
            found.append(f"allocation:{category}:{count}/{wanted}")
    return found
