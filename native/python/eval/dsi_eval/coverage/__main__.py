"""python3 -m dsi_eval.coverage evidence | digest ROWS | upstream | verification [current|before] | live [current|before] | chain [current|before] | portfolio

The four website checks need DSI_WEBSITE_REPO, a clone of the website with the locked commits, and Node. Without them they
exit with code 6 (unavailable). `live` also needs DSI_LENDING_PROGRAM and DSI_LENDING_PROGRAM_SHA256, and
`chain` needs DSI_CHAIN_PROGRAM and DSI_CHAIN_PROGRAM_SHA256. The synthetic `portfolio` check needs DSI_DOMAIN_PROGRAM and DSI_DOMAIN_PROGRAM_SHA256. Exit 1 means that a result differs from what is recorded.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence

from ..core.canonical import pretty
from ..core.errors import DsiError
from . import chain, portfolios
from .evidence import check_evidence, load_record, render
from .generate import QUERY, snapshot
from .live import compare as compare_live
from .native_lending import from_environment
from .program import named
from .shares import coverage
from .upstream import compare as compare_upstream
from .verification import verify

USAGE = "usage: python3 -m dsi_eval.coverage evidence | digest ROWS | upstream | verification [current|before] | live [current|before] | chain [current|before] | portfolio\n"


def _website_check(name: str, revision: str) -> int:
    repo = os.environ.get("DSI_WEBSITE_REPO")
    if name == "upstream":
        result = compare_upstream(repo)
        wrong = any(u["disagree"] for u in result["upstream"].values())
    elif name == "verification":
        result = verify(repo, revision=revision)
        wrong = result["unexplained"] > 0
    elif name == "chain":
        result = chain.compare(repo, named("chain", os.environ, chain.PROGRAM, chain.DIGEST), revision=revision)
        wrong = chain.problems(result) > 0
    else:
        lending = from_environment(os.environ)
        result = compare_live(repo, lending, revision=revision)
        if lending is not None:  # beside the digest of the result, which does not depend on who did the arithmetic
            result["lending"] = lending.record()
        wrong = bool(result["changed"] or result["morpho_boundary"]["unexplained"])
    sys.stdout.write(pretty(result))
    return 1 if wrong else 0


def main(argv: Sequence[str]) -> int:
    action, *rest = argv or [""]
    try:
        if action == "portfolio" and not rest:
            program, selected = portfolios.from_environment(os.environ), portfolios.cases()
            try:
                report = portfolios.evaluate(program, selected)
            except DsiError as error:
                if error.exit != 6:
                    raise
                sys.stdout.write(
                    pretty(
                        {
                            "schema": "dsi.portfolio-assurance/1",
                            "revision": portfolios.REVISION,
                            "revision_role": "synthetic_call_fixture",
                            "counts": {"unrun": len(selected)},
                            "reason": error.code,
                        }
                    )
                )
                return 6
            sys.stdout.write(pretty(report))
            return int(report["counts"].get("incorrect", 0) > 0)
        if action == "evidence" and not rest:
            sys.stdout.write(render(check_evidence(load_record())))
            return 0
        if action == "digest" and len(rest) == 1 and rest[0].isascii() and rest[0].isdigit() and int(rest[0]) > 0:
            sys.stdout.write(coverage(snapshot(f"bench:{int(rest[0])}", int(rest[0])), QUERY)["digest"] + "\n")
            return 0
        if (action == "upstream" and not rest) or (action in ("verification", "live", "chain") and rest in ([], ["current"], ["before"])):
            return _website_check(action, *(rest or ["current"]))
    except DsiError as error:
        sys.stderr.write(f"not run: {error}\n")
        return error.exit
    sys.stderr.write(USAGE)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
