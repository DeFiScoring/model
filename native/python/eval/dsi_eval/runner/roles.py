"""What each specialist role would have to show, and what exists today. A role without cases is listed as such, so that a gap cannot read as a pass."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core import contracts
from ..core.canonical import order
from ..core.stats import flawless_n

#: The model or tool roles of the shared contract. People are not qualified here. Service roles belong to the control
#: plane and need no qualification, so they have no evidence gap.
ROLES: tuple[str, ...] = contracts.roles()["specialist"]
#: Task kinds that bear on a role. An empty tuple means that this suite cannot test the role.
ROLE_KINDS: Mapping[str, tuple[str, ...]] = {
    "lead-orchestrator": (),
    "principal-architect": (),
    "repository-analyst": ("comprehension",),
    "defi-researcher": ("protocol-research",),
    "protocol-specialist": ("protocol-research",),
    "contract-assurance-analyst": (),
    "quant-researcher": ("domain-calculation",),
    "financial-mathematician": ("domain-calculation",),
    "python-ml-engineer": (),
    "typescript-cloudflare-engineer": ("routine-bug", "multi-file-feature"),
    "blockchain-data-engineer": ("chain-reconstruction",),
    "test-simulation-engineer": (),
    "data-integrity-analyst": ("chain-reconstruction",),
    "security-reviewer": ("security",),
    "independent-code-reviewer": (),
    "documentation-evidence-editor": (),
}


def role_plan(slots: Sequence[Mapping[str, Any]], *, target: float = 0.8) -> list[dict[str, Any]]:
    """target: the family pass rate that a role should show at 95% confidence."""
    need = flawless_n(target)
    if need is None:
        raise TypeError("target")
    rows = []
    for role in sorted(ROLES, key=order):
        kinds = ROLE_KINDS.get(role, ())
        mine = [s for s in slots if s["kind"] in kinds]
        families = len({s["family"] for s in mine})
        rows.append(
            {
                "role": role,
                "kinds": list(kinds),
                "cases": len(mine),
                "families": families,
                "families_needed": need,
                "blind_families": len({s["family"] for s in mine if s["split"] == "heldout"}),
                "evidence_gap": "no_cases_for_role" if not kinds else "too_few_families" if families < need else "no_blind_cases",
                "status": "not_qualified",
            }
        )
    return rows
