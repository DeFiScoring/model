"""python3 -m dsi_eval.adaptation table | drafts | rehearse. Everything is invented, and nothing outside a temporary folder is written."""

from __future__ import annotations

import sys

from ..core.canonical import indented
from ..core.errors import EXIT
from .config import drafts, preflight
from .example import rehearsal, table

COMMANDS = {"table": table, "drafts": lambda: [preflight(c) for c in drafts()], "rehearse": rehearsal}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in COMMANDS:
        print(f"usage: python3 -m dsi_eval.adaptation {' | '.join(COMMANDS)}", file=sys.stderr)
        return EXIT["usage"]
    print(indented(COMMANDS[argv[0]]()))
    return EXIT["ok"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
