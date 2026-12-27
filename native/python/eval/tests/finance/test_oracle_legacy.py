"""The oracle against the old JavaScript. A difference is either in `KNOWN`, with its smallest case below, or a failure."""

import unittest
from collections import Counter

from dsi_eval.core.prng import Rng
from dsi_eval.finance import vectors
from dsi_eval.finance.oracle import answer
from dsi_eval.finance.oracle.rounding import RAY, U256, WAD
from dsi_eval.finance.ranges import Ranges, range_problems
from tests import legacy
from tests.finance import legacy_finance

COUNT = 15_000
RANGES = Ranges()
KNOWN = {
    "comet_quote_takes_a_base_price_of_zero": "Comet stops with BadPrice; the old code says that the amount buys nothing",
    "morpho_refuses_an_lltv_of_zero": "idle markets of Morpho Blue have an LLTV of zero; the old code calls it bad_factor",
}


def known(row, ours, old):
    q = row["input"]
    if row["family"] == "comet.quote" and q["base"]["price"] == "0" and old == {"status": "ok", "value": {"collateral": "0"}}:
        return "comet_quote_takes_a_base_price_of_zero"
    if row["family"].startswith("morpho.") and q.get("lltv") == "0" and old.get("reason") == "bad_factor":
        return "morpho_refuses_an_lltv_of_zero"
    return None


def run(rows):
    """Counts, and every difference that nobody explained."""
    counts, bad, by_id = Counter(), [], {r["id"]: r for r in rows}
    for name, old in legacy_finance.answers(rows).items():
        row = by_id[name]
        ours = answer(row["family"], row["input"])
        if why := known(row, ours, old):
            counts[why] += 1
        elif ours["status"] != "ok" and (old["status"] != "ok" or old["value"].get("outcome") == "inconsistent_input"):
            counts["neither_gives_a_number"] += 1
        elif ours["status"] != old["status"]:
            bad.append((name, ours, old))
        else:
            wrong = [f for f, v in old["value"].items() if f in ours["value"] and f != "shortfall" and not _equal(ours["value"][f], v)]
            if "shortfall" in ours["value"]:
                problems, gap = range_problems(RANGES, name, ours["value"], old["value"]["shortfall"])
                bad += [(name, *p) for p in problems] + ([(name, gap)] if gap else [])
            counts["agree"] += not wrong
            bad += [(name, f, ours["value"][f], old["value"][f]) for f in wrong]
    return counts, bad


def _equal(ours, old):
    return ours == old or (old == "exceeds_position" and ours in ("exceeds_collateral", "exceeds_debt"))


def adversarial():
    """One unit around each threshold, dust, the ends of uint256, rounding ties and several numbers of decimals."""
    now = vectors.NOW
    fresh = {"status": "observed", "observed_at": vectors.SEEN["fresh"], "known_at": now}
    rows = []

    def add(family, value):
        rows.append({"id": f"{family}/{len(rows)}", "family": family, "input": value})

    for release in sorted(vectors.RULES):
        for decimals in (0, 6, 8, 18, 36):
            for units in (0, 1, 10**decimals, 3 * 10**decimals // 2, 10**decimals * 10**6 + 1):
                for index in (RAY, RAY + 1, RAY + RAY // 2):
                    for owed in (0, 1, max(0, units * 4 // 5 // 10**decimals * 10**8) + 1):
                        price = fresh | {"value": "100000000"}
                        leg = {"side": "collateral", "scaled_balance": str(units), "index_ray": str(index), "decimals": decimals, "price": price, "enabled_as_collateral": True}
                        debt = {"side": "debt", "scaled_balance": str(owed), "index_ray": str(index), "decimals": 8, "price": price}
                        for threshold in (0, 1, 8000):
                            legs = [leg | {"liquidation_threshold_bps": threshold, "ltv_bps": 0}, debt]
                            add("aave.account", {"release": release, "as_of": now, "max_price_age_seconds": 3600, "base_decimals": 8, "legs": legs})
    sides = (("shares", (0, 1, 10**6, 10**12, U256)), ("collateral", (0, 1, 10**18, U256)), ("price", (0, 1, 10**36, U256)))
    for shares in sides[0][1]:
        for collateral in sides[1][1]:
            for price in sides[2][1]:
                market = {"borrow_assets": "1000000", "borrow_shares": str(max(shares, 10**12)), "shares": str(shares), "rate": "0", "seconds": 0}
                for lltv in (1, 86 * 10**16, WAD - 1):
                    q = market | {"collateral": str(collateral), "price": str(price), "lltv": str(lltv)}
                    add("morpho.position", q)
                    add("morpho.liquidate", q | {"seized": str(collateral)})
    for principal in (0, 1, 2, 10**15, U256):
        for balance in (0, 1, 10**18, U256):
            for price in (0, 1, 10**8, U256):
                for factor in (0, 1, WAD - 1, WAD):
                    asset = {
                        "balance": str(balance),
                        "price": str(price),
                        "scale": str(WAD),
                        "borrow_factor": str(factor),
                        "liquidate_factor": str(factor),
                        "liquidation_factor": str(factor),
                    }
                    add(
                        "comet.account",
                        {"principal": str(principal), "borrow_index": str(10**15 + principal % 2), "base": {"price": "100000000", "scale": "1000000"}, "assets": [asset]},
                    )
    return rows


def small_cascade(g):
    """Few units and thin books, so that borrowers compete for the same bids."""
    positions = [{"units": str(g.int(0, 6)), "debt": str(g.int(0, 40)), "threshold": g.pick(["0.5", "0.8", "0.9", "0"])} for _ in range(g.int(1, 6))]
    rules = {"shock": g.pick(["0", "0.05", "0.1"]), "depth_lost": g.pick(["0", "0.5"]), "oracle": g.pick(["live", "frozen"]), "bonus": g.pick(["0", "0.05"])}
    rules |= {"close_factor": g.pick(["1", "0.5"]), "min_repay": g.pick(["1", "0.01"]), "max_rounds": 60}
    return {"price": str(g.int(2, 12)), "positions": positions, "bids": [[str(g.int(1, 12)), str(g.int(1, 6))] for _ in range(g.int(0, 4))]} | rules


@unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
class AgainstTheOldCode(unittest.TestCase):
    def test_seeded_cases(self):
        counts, bad = run(list(vectors.cases("legacy-1", COUNT)))
        self.assertEqual(bad[:5], [])
        self.assertGreater(counts["agree"], 9_000)
        self.assertEqual(set(counts), {"agree", "neither_gives_a_number", *KNOWN})

    def test_adversarial_cases(self):
        rows = adversarial()
        counts, bad = run(rows)
        self.assertEqual(bad[:5], [])
        self.assertGreater(counts["agree"], 3_000)
        self.assertGreater(counts["neither_gives_a_number"], 100)

    def test_the_first_safe_price_is_where_the_old_verdict_changes(self):
        rows, want = [], {}
        for i in range(300):
            q = vectors.case("safe", 5 + 15 * i)["input"]
            found = answer("comet.first_safe_price", q)["value"]
            for step, bad in ((0, False), (-1, True)):
                if found["outcome"] == "price" and int(found["price"]) + step > 0:
                    asset = q["asset"] | {"price": str(int(found["price"]) + step), "borrow_factor": "0", "liquidation_factor": "0"}
                    rows.append({"id": f"{i}/{step}", "family": "comet.account", "input": {k: q[k] for k in ("principal", "borrow_index", "base")} | {"assets": [asset]}})
                    want[f"{i}/{step}"] = bad
        got = {k: v["value"]["liquidatable"] for k, v in legacy_finance.answers(rows).items()}
        self.assertEqual(got, want)
        self.assertGreater(len(want), 200)


@unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
class SmallestDifferences(unittest.TestCase):
    """Defects of the old code, or limits of it. Each is written out, and the Rust side should not repeat it."""

    def one(self, family, value):
        return answer(family, value), legacy_finance.answers([{"id": "x", "family": family, "input": value}])["x"]

    def test_a_base_price_of_zero_buys_nothing(self):
        asset = {"price": "1", "scale": "1", "liquidation_factor": str(WAD)}
        ours, old = self.one("comet.quote", {"asset": asset, "base": {"price": "0", "scale": "1"}, "storefront_factor": "0", "amount": "1"})
        self.assertEqual((ours, old), ({"status": "unknown", "reason": "price_is_zero"}, {"status": "ok", "value": {"collateral": "0"}}))

    MARKET = {"borrow_assets": "0", "borrow_shares": "0", "shares": "0", "collateral": "0", "price": "0", "lltv": "0", "rate": "0", "seconds": 0}

    def test_an_idle_morpho_market_is_refused(self):
        ours, old = self.one("morpho.position", self.MARKET)
        self.assertEqual((ours["status"], ours["value"]["liquidatable"], old), ("ok", False, {"status": "refused", "reason": "bad_factor"}))

    def test_the_morpho_capacity_can_be_one_more_than_the_contract_accepts(self):
        # debt = ceil(10**6 * 6 / (2 * 10**6)) = 3 and the limit is floor(5 * 0.9) = 4, so limit - debt is 1.
        # A loan of 1 makes ceil(2 * 10**6 / 6) = 333,334 shares, and then the debt is ceil(1,333,334 * 7 / 2,333,334) = 5.
        market = self.MARKET | {"borrow_assets": "5", "borrow_shares": "1000000", "shares": "1000000", "collateral": "5", "price": str(10**36), "lltv": str(9 * 10**17)}
        ours, old = self.one("morpho.position", market)
        self.assertEqual((ours["value"]["headroom"], ours["value"]["borrowable"], old["value"]["headroom"]), ("1", "0", "1"))
        after = market | {"borrow_assets": "6", "borrow_shares": "1333334", "shares": "1333334"}
        self.assertTrue(self.one("morpho.position", after)[1]["value"]["liquidatable"])

    THIN = {
        "price": "120",
        "shock": "0",
        "depth_lost": "0",
        "oracle": "live",
        "close_factor": "1",
        "bonus": "0",
        "min_repay": "1",
        "max_rounds": 9,
        "positions": [{"units": "10", "debt": "900", "threshold": "0.7"}],
        "bids": [["100", "1"]],
    }

    def test_a_thin_book_gives_a_range(self):
        """Debt 900, ten units, one bid for one unit at 100. Until pull request 106 the old code said that 0 is not covered; it can be 800."""
        raw = legacy.call([legacy_finance.cascade_call(self.THIN)])[0]["ok"]
        nobody = {"accounts": 0, "debt": "0"}
        self.assertEqual(raw["shortfall"], {"value": None, "reason": "bids_too_thin", "bounds": {"lower": "0", "upper": "800"}, "left_out": nobody})
        self.assertEqual(answer("stress.break_even_cascade", self.THIN)["value"]["shortfall"], {"lower": "0", "worst_case": "800", "left_out": nobody})

    def test_the_old_range_holds_the_exact_worst_case(self):
        g, seen, bad, rows = Rng("ranges"), Ranges(), [], []
        for i in range(4000):
            rows.append({"id": f"r{i}", "family": "stress.break_even_cascade", "input": small_cascade(g) if i % 2 else vectors._break_even(g)})
        for name, old in legacy_finance.answers(rows).items():
            ours = answer("stress.break_even_cascade", rows[int(name[1:])]["input"])
            self.assertEqual((ours["status"], old["status"]), ("ok", "ok"), name)
            problems, gap = range_problems(seen, name, ours["value"], old["value"]["shortfall"])
            bad += [(name, *p) for p in problems]
            self.assertIsNone(gap)
        self.assertEqual(bad, [])
        self.assertGreater(seen.exact, 3500)
        self.assertGreater(seen.loose, 50)  # the old upper end is safe and not always reached
        self.assertGreater(seen.not_judged, 10)
        self.assertLessEqual(seen.excess, 1)

    def test_the_two_cascades_have_different_rules(self):
        """The textbook liquidator sells below break-even, and the one of the laboratory waits."""
        q = {"price": "120", "shock": "0", "oracle": "frozen", "max_rounds": 9, "bids": [["100", "10"]]}
        ours = answer("stress.cascade", q | {"positions": [self.THIN["positions"][0] | {"bonus": "0", "close_factor": "1"}]})["value"]
        old = answer("stress.break_even_cascade", self.THIN | {"oracle": "frozen", "bids": q["bids"]})["value"]
        self.assertEqual((ours["debt_repaid"], old["debt_repaid"]), ("900", "0"))
