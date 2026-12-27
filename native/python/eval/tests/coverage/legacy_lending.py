"""A `LendingReference` for tests that asks the frozen JavaScript module of the lending domain. It goes at cutover (#110)."""

from typing import Any

from dsi_eval.coverage.live import INDEX_SCALE, CometVerdict, MorphoMarket, MorphoVerdict
from tests import legacy

COMET, MORPHO = "src/domain/lending/comet.mjs", "src/domain/lending/morpho.mjs"


def _big(n: int) -> dict[str, str]:
    return {"$big": str(n)}


def _bigs(**numbers: int) -> dict[str, Any]:
    return {name: _big(n) for name, n in numbers.items()}


def _market(m: MorphoMarket) -> dict[str, Any]:
    return _bigs(borrowAssets=m.borrow_assets, borrowShares=m.borrow_shares, lltv=m.lltv)


def _ask(module: str, export: str, rows: list[list[Any]]) -> list[Any]:
    return [r["ok"] for r in legacy.call([{"module": module, "export": export, "args": args} for args in rows])]


class LegacyLending:
    def comet(self, positions):
        rows = []
        for p in positions:
            assets = [
                _bigs(balance=a.balance, price=a.price, scale=a.scale, borrowFactor=a.borrow_factor, liquidateFactor=a.liquidate_factor, liquidationFactor=a.liquidation_factor)
                for a in p.assets
            ]  # fmt: skip
            base = _bigs(price=p.base_price, scale=p.base_scale)
            rows.append([{**_bigs(principal=p.principal, borrowIndex=p.borrow_index), "base": base, "assets": assets}])
        return [CometVerdict(int(o["debt"]["$big"]), o["liquidatable"]) for o in _ask(COMET, "account", rows)]

    def morpho_accrued(self, accruals):
        after = _ask(MORPHO, "accrue", [[_market(a.market), _big(a.rate), _big(a.seconds)] for a in accruals])
        markets = [MorphoMarket(*(int(m[k]["$big"]) for k in ("borrowAssets", "borrowShares", "lltv"))) for m in after]
        debts = _ask(MORPHO, "toAssetsUp", [[_big(a.shares), _market(m)] for a, m in zip(accruals, markets, strict=True)])
        return [(m, int(d["$big"])) for m, d in zip(markets, debts, strict=True)]

    def morpho(self, positions):
        rows = [[_bigs(shares=p.shares, collateral=p.collateral), _market(p.market), _big(p.price)] for p in positions]
        return [MorphoVerdict(int(o["debt"]["$big"]), int(o["limit"]["$big"]), o["liquidatable"]) for o in _ask(MORPHO, "position", rows)]


class StubLending:
    """A stub. Its numbers are right only for an index of one and no interest, which is enough to build the cases."""

    stub = True

    def comet(self, positions):
        assert all(p.borrow_index == INDEX_SCALE for p in positions)
        value = [sum(a.balance * a.price // a.scale * a.liquidate_factor // 10**18 for a in p.assets) for p in positions]
        return [CometVerdict(p.principal, v < p.principal * p.base_price // p.base_scale) for p, v in zip(positions, value, strict=True)]

    def morpho_accrued(self, accruals):
        return [(a.market, a.shares * a.market.borrow_assets // a.market.borrow_shares + 1) for a in accruals]

    def morpho(self, positions):
        return [MorphoVerdict(1, 2, False) for _ in positions]
