"""Emit a synthetic adaptation packet for the cross-process registry contract test."""

import json
import sys

from dsi_eval.adaptation.example import statement
from dsi_eval.adaptation.state import statement_problems
from dsi_eval.core.canonical import digest, seal


def main() -> None:
    given = json.load(sys.stdin)
    profile = given.pop("profile")
    receipt = seal({"schema": "dsi.portfolio-receipt/1", "profile": digest(profile), "synthetic": True, "identity": "unverified", "result": "completed", "verdict": "defer"})
    proposal = statement(profile, evidence=[digest(receipt)], **given)
    if statement_problems(proposal):
        raise SystemExit("invalid adaptation fixture")
    print(json.dumps({"statement": proposal, "receipts": [receipt]}))


if __name__ == "__main__":
    main()
