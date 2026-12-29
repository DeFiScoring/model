"""`dsi-intelligence specialists`: lists the profiles, shows one, or runs the synthetic demo."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ...core.canonical import pretty
from ...core.errors import EXIT, fail
from ...core.options import parse

NAME = "specialists"
SUMMARY = "Unqualified specialist profiles: list | show NAME | demo [--json]"


async def run(argv: Sequence[str], io: Any) -> int:
    # Every start of the command line reads this file. The claim rules are slow to load, so they wait until they are needed.
    from .catalog import profile, profiles

    v, rest = parse(argv, {"json": "flag"}, True)
    match rest:
        case ["list"]:
            for p in profiles().values():
                io.out(f"{p['id']}@{p['version']}  {p['digest'][:12]}  {', '.join(p['families'])}\n")
            io.out("Status of all: unqualified, research only.\n")
        case ["show", name]:
            io.out(pretty(profile(name)))
        case ["demo"]:
            from .demo import run_demo

            results = await run_demo()
            if v.get("json"):
                io.out(pretty(results))
            else:
                io.out("Synthetic demo. The model is a script and the tools give fixed answers.\n")
                for r in results:
                    _show(r, io)
            return EXIT["ok"] if all(r["ok"] for r in results) else EXIT["failed"]
        case _:
            fail("usage", "unknown_action", "list | show NAME | demo")
    return EXIT["ok"]


def _show(r: dict[str, Any], io: Any) -> None:
    x = r["result"]
    io.out(f"\n{r['profile']}: {'as expected' if r['ok'] else 'UNEXPECTED'}, {x['status']}, {x['qualification']}\n")
    for c in x["claims"]:
        io.out(f"  shown ({c['mark']}, {c['type']}, {c['support']}): {c['text']}\n")
    for c in x["answer"]["rejected_claims"]:
        io.out(f"  withheld: {c['reason']}\n")
    io.out(f"  doubts: {', '.join(x['uncertainty']) or 'none'}\n")
