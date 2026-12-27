"""The initial question map.

A title is given only where this repository already shows it in public. The other titles stay None until the owner
supplies them. They are not guessed.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

_TITLES = {
    "R01": "Historical Data and Outcome Labels", "R03": "Source Independence and Provenance", "R04": "Protocol and Asset Admission",
    "R05": "Data Licences and Intended Uses", "R06": "Methodology Governance and Independent Review", "R07": "Privacy, Corrections and Retention",
    "R08": "Empirical Benchmarks and Monitoring", "R11": "Security and Tenant Assurance", "R12": "Blockchain Node Operations",
    "R13": "Protocol Control and Upgrade Exposure", "R15": "Cross-Chain Claims and Finality",
}
_IDS = tuple(f"R{n:02d}" for n in range(1, 19))
QUESTIONS: tuple[Mapping[str, str | None], ...] = tuple(MappingProxyType({"id": id, "title": _TITLES.get(id)}) for id in _IDS)


def is_question(id: object) -> bool:
    return isinstance(id, str) and id in _IDS
