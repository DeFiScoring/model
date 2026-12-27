"""The lending arithmetic of the Rust library, as a `LendingReference` for `live.py`.

The program is `lending_trace` of `dsi-finance`: one `[kind, input]` for each line in, one canonical result for each line
out. It sends no identifiers. So every answer is compared with the evaluator's own formulas (`finance/oracle/`), which
share no code with it. An answer that is wrong, in another unit, or on the wrong line cannot pass.

The digest of the program is required. Checked bytes are copied and the copy is what runs, so a file that changes between
the check and the start is not run. A program that is absent gives `unavailable`, other bytes give `drift`, and every
other problem gives `failed`. Nothing here is a sandbox: name only a program that you built.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, loads, sha256
from ..core.errors import fail
from ..finance.oracle import comet as comet_rules
from ..finance.oracle import morpho as morpho_rules
from ..finance.oracle.rounding import WAD, Unknown, down
from ..runner.process import ProcessFailure, run_process
from .live import Accrual, CometPosition, CometVerdict, MorphoMarket, MorphoPosition, MorphoVerdict

Json = dict[str, Any]
PROGRAM, DIGEST = "DSI_LENDING_PROGRAM", "DSI_LENDING_PROGRAM_SHA256"
MAX_ROWS = 20_000
MAX_PROGRAM_BYTES = 1 << 28
_ROW_BYTES = 4096  # the longest answer has a dozen numbers of 78 digits
_CODES = {"tool_timeout": "lending_program_timeout", "output_too_large": "lending_answer_too_large"}


def _comet_job(p: CometPosition) -> Json:
    assets = [
        {
            "balance": str(a.balance),
            "price": str(a.price),
            "scale": str(a.scale),
            "borrowFactor": str(a.borrow_factor),
            "liquidateFactor": str(a.liquidate_factor),
            "liquidationFactor": str(a.liquidation_factor),
        }
        for a in p.assets
    ]
    return {"principal": str(p.principal), "borrowIndex": str(p.borrow_index), "base": {"price": str(p.base_price), "scale": str(p.base_scale)}, "assets": assets}


def _comet_expected(p: CometPosition) -> Json:
    assets = [
        {
            "balance": str(a.balance),
            "price": str(a.price),
            "scale": str(a.scale),
            "borrow_factor": str(a.borrow_factor),
            "liquidate_factor": str(a.liquidate_factor),
            "liquidation_factor": str(a.liquidation_factor),
        }
        for a in p.assets
    ]
    q = {"principal": str(p.principal), "borrow_index": str(p.borrow_index), "base": {"price": str(p.base_price), "scale": str(p.base_scale)}, "assets": assets}
    own = comet_rules.account(q)
    return {"debt": own["debt"], "debtValue": own["debt_value"], "liquidation": own["liquidation_limit"], "liquidatable": own["liquidatable"]}


def _morpho_job(p: MorphoPosition, rate: int, seconds: int) -> Json:
    market = {"borrowAssets": str(p.market.borrow_assets), "borrowShares": str(p.market.borrow_shares), "lltv": str(p.market.lltv)}
    position = {"shares": str(p.shares), "collateral": str(p.collateral)}
    return {"market": market, "position": position, "price": str(p.price), "rate": str(rate), "seconds": str(seconds), "part": "1"}


def _morpho_expected(p: MorphoPosition, rate: int, seconds: int) -> Json:
    """The parts of the oracle, and not its whole check: `live.py` also draws a position of one share more than its market
    has. Its published numbers include that one, and the arithmetic is still defined."""
    m = p.market
    assets = morpho_rules.accrued(m.borrow_assets, rate, seconds)
    debt = morpho_rules.Totals(assets, m.borrow_shares).owed(p.shares)
    limit = down(down(p.collateral, p.price, morpho_rules.ORACLE_SCALE), m.lltv, WAD)
    return {"borrowAssets": str(assets), "debt": str(debt), "limit": str(limit), "liquidatable": p.shares > 0 and limit < debt}


def _program_bytes(path: Path) -> bytes:
    try:
        if not path.is_absolute() or not path.is_file():
            fail("unavailable", "lending_program_missing")
        if path.stat().st_size > MAX_PROGRAM_BYTES:
            fail("failed", "lending_program_too_large")
        return path.read_bytes()
    except OSError:
        fail("unavailable", "lending_program_missing")


class NativeLending:
    """Runs one bounded process for each batch and keeps a record of what was asked and answered."""

    def __init__(self, program: Path, program_sha256: str, *, timeout_s: float = 60) -> None:
        self.program, self.program_sha256, self.timeout_s = program, program_sha256, timeout_s
        self.batches: list[Json] = []

    def record(self) -> Json:
        return {"program_sha256": self.program_sha256, "batches": self.batches}

    def _run(self, data: bytes, rows: int) -> bytes:
        body = _program_bytes(self.program)
        if sha256(body) != self.program_sha256:
            fail("drift", "lending_program_changed")
        with tempfile.TemporaryDirectory(prefix="dsi-lending-") as folder:
            copy = Path(folder).resolve() / "program"
            copy.write_bytes(body)
            copy.chmod(0o500)
            try:
                return run_process([str(copy)], data, timeout_s=self.timeout_s, max_output=rows * _ROW_BYTES)
            except ProcessFailure as e:
                if e.code == "tool_unavailable":
                    fail("unavailable", "lending_program_cannot_start")
                fail("failed", _CODES.get(e.code, "lending_program_failed"))

    def _ask(self, kind: str, jobs: Sequence[Json], expected: Sequence[Json]) -> list[Json]:
        if len(jobs) > MAX_ROWS:
            fail("refused", "lending_batch_too_large")
        if not jobs:
            return []
        data = b"".join(json.dumps([kind, job], separators=(",", ":")).encode("ascii") + b"\n" for job in jobs)
        out = self._run(data, len(jobs))
        lines = out.split(b"\n")
        if lines.pop() != b"" or len(lines) != len(jobs):
            fail("failed", "lending_answer_count")
        answers = []
        for number, (line, want) in enumerate(zip(lines, expected, strict=True)):
            try:
                answer = loads(line)
            except CanonicalError:
                fail("failed", "lending_answer_unreadable", f"row {number}")
            if not isinstance(answer, Mapping) or "error" in answer:
                fail("failed", "lending_answer_refused", f"row {number}")
            # The type counts too: a number that is not a text, or a 1 for a true, is another answer.
            if any(type(answer.get(k)) is not type(v) or answer[k] != v for k, v in want.items()):
                fail("failed", "lending_answer_differs", f"row {number}")
            answers.append(dict(answer))
        self.batches.append({"kind": kind, "rows": len(jobs), "request_sha256": sha256(data), "answer_sha256": sha256(out)})
        return answers

    def comet(self, positions: Sequence[CometPosition]) -> list[CometVerdict]:
        answers = self._ask("comet", [_comet_job(p) for p in positions], [_own(_comet_expected, p) for p in positions])
        return [CometVerdict(int(a["debt"]), a["liquidatable"]) for a in answers]

    def _morpho(self, rows: Sequence[tuple[MorphoPosition, int, int]]) -> list[Json]:
        return self._ask("morpho", [_morpho_job(*row) for row in rows], [_own(_morpho_expected, *row) for row in rows])

    def morpho_accrued(self, accruals: Sequence[Accrual]) -> list[tuple[MorphoMarket, int]]:
        # The debt does not depend on the collateral or its price, so any will do.
        answers = self._morpho([(MorphoPosition(a.shares, 1, 1, a.market), a.rate, a.seconds) for a in accruals])
        return [(MorphoMarket(int(x["borrowAssets"]), a.market.borrow_shares, a.market.lltv), int(x["debt"])) for a, x in zip(accruals, answers, strict=True)]

    def morpho(self, positions: Sequence[MorphoPosition]) -> list[MorphoVerdict]:
        return [MorphoVerdict(int(a["debt"]), int(a["limit"]), a["liquidatable"]) for a in self._morpho([(p, 0, 0) for p in positions])]


def _own(rule: Any, *row: Any) -> Json:
    """What the evaluator itself calculates. A question that it cannot answer is not asked."""
    try:
        found: Json = rule(*row)
    except Unknown:  # a refusal is one of these too
        fail("refused", "lending_question_not_checkable")
    return found


def from_environment(variables: Mapping[str, str]) -> NativeLending | None:
    """None when no program is named. A program without its digest is a mistake in the call."""
    program, wanted = variables.get(PROGRAM), variables.get(DIGEST)
    if not program and not wanted:
        return None
    if not program or not wanted or len(wanted) != 64 or not set(wanted) <= set("0123456789abcdef"):
        fail("usage", "lending_program_and_digest_are_needed")
    return NativeLending(Path(program), wanted)
