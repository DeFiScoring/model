"""90 questions on an invented corpus, written by an author who had not seen the retriever.

Both halves are spent: the rules were chosen on one, and the other was opened once. No runtime module reads this file.
"""

from __future__ import annotations

from typing import Any

from ...knowledge.release.exclusion import exclusion_list
from .corpus import load_cases, pools_of

INDEPENDENT = load_cases("independent.v1.json")


def independent_pools() -> dict[str, Any]:
    return pools_of(INDEPENDENT, exclusion_list(version="independent"))
