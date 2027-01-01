"""Admits one synthetic entry to the engineering memory with the real program, for intelligence_authority_test.go.

The input is JSON on standard input. "authority" holds the places of a test authority, which
checks the signature of the envelope. With null the entry is admitted in simulation, and the store then says so.
"""

import json
import sys
import time

from dsi_intelligence.approvals.adapters import MemoryAdmission
from dsi_intelligence.approvals.service import connect
from dsi_intelligence.assistant.sources import open_knowledge, read_exclusion
from dsi_intelligence.core.times import iso
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.store import open_memory, revocations_of


def main() -> None:
    given = json.load(sys.stdin)
    exclusion = read_exclusion(given["exclusions"])
    with open(given["release"]["keyring"], encoding="utf-8") as f:
        release = {**given["release"], "keyring": json.load(f)}
    store = open_knowledge(release, exclusion, lambda: time.time() * 1000)["store"]
    settings = {**given["memory"], "impact": create_impact_map(), "revocations": revocations_of(store), "exclusion": exclusion}
    entry = {"experience": given["experience"], "receipts": given["receipts"], "at": iso(time.time() * 1000)}
    if given["authority"] is None:
        out = open_memory(**settings, simulated=True).admit(**entry, decision=given["decision"])
    else:
        door = MemoryAdmission(
            connect(**given["authority"]), lambda check, standing: open_memory(**settings, authenticate=check, standing=standing),
        )
        out = door.admit(given["decision"], **entry, context=given["context"], authors=given["authors"])
    print(out["status"], out.get("code") or "")


main()
