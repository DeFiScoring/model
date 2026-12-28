"""An invented walk through the decision and the rollback. No number here measures anything."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from ..core.canonical import digest
from ..learning.experiment import GUARDED_KINDS, option_result
from ..protocol.values import get
from .decision import decide, measurement
from .promotion import rehearse
from .state import STATEMENT, State, Trust, profile_of

Json = dict[str, Any]
START, NOW, END, AFTER = "2026-06-01T00:00:00Z", "2026-06-10T00:00:00Z", "2026-08-01T00:00:00Z", "2026-08-02T00:00:00Z"
CONTROL, CORPUS = digest("the unchanged configuration"), digest("the corpus")
TASK, SCOPE = "protocol_questions", {"max_classification": "internal", "risk_ceiling": "low"}
_EFFECTS = (("prompt-constraint", 0.01, [-0.01, 0.03], 0), ("deterministic-tool", 0.12, [0.06, 0.18], 0), ("retrieval", 0.14, [0.07, 0.2], 1))


def table() -> Json:
    def one(option: str, difference: float, ci95: list[float], lost: int) -> Json:
        comparison = {"baseline": "control", "accuracy": {"difference": difference, "ci95": ci95, "families": 80}}
        kinds = {k: {"lost": lost if k == "security" else 0} for k in GUARDED_KINDS}
        made = option_result(option=option, gap="stale-source", evidence="synthetic", comparison=comparison, by_kind=kinds, mandatory_lost=0, min_effect=0.05)
        return measurement(made, control=CONTROL, corpus=CORPUS, measured_at=START, valid_until=END)

    return decide([one(*row) for row in _EFFECTS], control=CONTROL, corpus=CORPUS, now=NOW)


def statement(profile: Json, **over: Any) -> Json:
    body = {"schema": STATEMENT, "version": 1, "profile": digest(profile), "task_kind": TASK, "scope": SCOPE, "max_context_tokens": 4096, "evidence": [digest("invented receipt")]}
    return {**body, "measured": {"latency_ms_p95": None, "cost_per_accepted_micros": None}, "issued_at": START, "expires_at": END, **over}


def invented_decision(subject: Json, name: str) -> Json:
    """It has the form of a decision, and nobody made it. Only the verifier of this example accepts it."""
    who = {"id": "invented-owner", "role": "human-owner", "kind": "human"}
    head = {"schema": "dsi.decision.v1", "id": f"decision.{name}", "kind": "human-approval", "subject": {"kind": "evidence", "digest": digest(subject)}, "outcome": "allow"}
    return {**head, "reason": "invented", "decided_by": who, "policy_digest": None, "evidence_ids": [], "decided_at": NOW, "expires_at": END}


def rehearsal() -> Json:
    """An old version is in place. A new one is rehearsed, then the data behind it is withdrawn, and the state is read again."""
    trust = Trust(("invented-builder",), lambda d: get(d, "reason") == "invented", lambda name: name)
    ask: Json = {"task_kind": TASK, "scope": SCOPE, "context_tokens": 1024, "trust": trust}
    with tempfile.TemporaryDirectory(prefix="dsi-example-") as made:
        root = Path(made)
        profiles = []
        for name in ("old", "new"):
            (root / name).mkdir()
            (root / name / "adapter.bin").write_text(f"invented {name}", "utf-8")
            profiles.append(profile_of(root / name, name=name, sources=[digest(f"data of {name}")]))
        old, new = profiles
        (root / "registry").mkdir()
        path = root / "registry" / "state.json"
        state = State.create(path)
        out: Json = {"empty": state.answer(old, now=NOW, **ask)}
        s = statement(old)
        out["old_signed"] = state.qualify(s, old, invented_decision(s, "one"), trust=trust, now=NOW)
        s = statement(new)
        out["rehearsal"] = rehearse(path.parent, "state.json", s, new, task_kind=TASK, scope=SCOPE, trust=trust, now=NOW)
        out["after_rehearsal"] = {"new": State.load(path).answer(new, now=NOW, **ask), "old": State.load(path).answer(old, now=NOW, **ask)}
        state.qualify(s, new, invented_decision(s, "two"), trust=trust, now=NOW)
        state.withdraw(digest("data of new"), reason="consent withdrawn", now=NOW)
        again = State.load(path, at_least=len(state.events))
        out["after_withdrawal"] = {"new": again.answer(new, now=NOW, **ask), "old": again.answer(old, now=NOW, **ask)}
        request = again.rollback_request(TASK, digest(old))
        out["rolled_back"] = again.roll_back(request, invented_decision(request, "three"), trust=trust, now=NOW)
        out["old_in_place"] = State.load(path).answer(old, now=NOW, **ask)
        out["old_after_its_end"] = State.load(path).answer(old, now=AFTER, **ask)
    return {"notice": "Everything here is invented.", **out}
