"""Known answers worked out by hand from the documentation, before the old code or the Rust code was opened.

`FROZEN` is the digest of 2,800 seeded cases with the answers of this oracle at that moment.
"""

import json
import unittest
from fractions import Fraction
from itertools import permutations
from unittest import mock

from dsi_eval.core.canonical import canonical, sha256
from dsi_eval.core.prng import Rng
from dsi_eval.finance import vectors
from dsi_eval.finance.oracle import FAMILIES, answer
from dsi_eval.finance.oracle.cascade import sell
from dsi_eval.finance.oracle.rounding import RAY, U256, WAD
from dsi_eval.finance.oracle.shortfall import MOST_SELLERS, Account, shortfall, worst_order

# The first answers were hashed (604da449...f7774c) before any file of the old lending or risk code was opened.
# After the comparison these rules changed, and no number did: Comet and Aave refuse a reserve that cannot exist,
# a liquidation without an amount is `inconsistent_input` before health is looked at, and an overflow inside the
# search for the largest loan no longer makes the whole answer unknown. The generator got one more family.
FROZEN = "29c1d7d6a1ad3a0702b3f64d54c0add963b100223142f961e0b1aca2546c505d"
RANGES = "b6bf4cfb10f63313d01f1a70038740d3c2d6679c7fb85ddc85c887793d273a63"
NOW = "2026-01-01T00:00:00Z"


def price(value, seen="2025-12-31T23:59:00Z", known=NOW, status="observed"):
    return {"status": status, "value": value, "observed_at": seen, "known_at": known}


def leg(side, units, value="100000000", decimals=8, index=RAY, threshold=8000, ltv=7500, enabled=True):
    out = {"side": side, "scaled_balance": str(units), "index_ray": str(index), "decimals": decimals, "price": value if isinstance(value, dict) else price(value)}
    return out | ({"enabled_as_collateral": enabled, "liquidation_threshold_bps": threshold, "ltv_bps": ltv} if side == "collateral" else {})


def aave(*legs, release="aave-v3.5"):
    return answer("aave.account", {"release": release, "as_of": NOW, "max_price_age_seconds": 3600, "base_decimals": 8, "legs": list(legs)})


class Aave(unittest.TestCase):
    def test_the_boundary_is_one_and_one_cent_crosses_it(self):
        for release in ("aave-v3.3", "aave-v3.7"):
            at = aave(leg("collateral", 100 * 10**8), leg("debt", 80 * 10**8), release=release)["value"]
            self.assertEqual((at["health_factor_wad"], at["exact_health_factor"], at["liquidatable"]), (str(WAD), "1", False))
            self.assertEqual((at["exact_ltv"], at["exact_buffer"], at["available_borrows_base"]), ("4/5", "0", "0"))
            past = aave(leg("collateral", 100 * 10**8), leg("debt", 8001 * 10**6), release=release)["value"]
            self.assertEqual((past["exact_health_factor"], past["liquidatable"]), ("8000/8001", True))
            one = aave(leg("collateral", 100 * 10**8), leg("debt", 80 * 10**8 + 1), release=release)["value"]
            self.assertTrue(one["liquidatable"])  # one unit of 10**-8

    def test_no_debt_is_not_a_ratio(self):
        out = aave(leg("collateral", 100 * 10**8))["value"]
        self.assertEqual((out["health_factor_wad"], out["exact_health_factor"], out["liquidatable"], out["available_borrows_base"]), (None, None, False, "7500000000"))
        self.assertIsNone(aave(leg("debt", 1))["value"]["exact_ltv"])
        self.assertEqual(aave(leg("debt", 1))["value"]["health_factor_wad"], "0")

    def test_zero_threshold_collateral(self):
        legs = (leg("collateral", 100, threshold=0, ltv=0), leg("collateral", 100, threshold=8000, ltv=8000), leg("debt", 10))
        self.assertEqual([aave(*legs, release=r)["value"]["total_collateral_base"] for r in ("aave-v3.4", "aave-v3.5", "aave-v3.6")], ["100", "100", "200"])
        self.assertEqual([aave(*legs, release=r)["value"]["average_threshold_bps"] for r in ("aave-v3.5", "aave-v3.6")], ["8000", "4000"])
        only = aave(leg("collateral", 100, threshold=0, ltv=0), leg("debt", 1), release="aave-v3.6")["value"]
        self.assertEqual((only["health_factor_wad"], only["available_borrows_base"], only["liquidatable"]), ("0", "0", True))

    def test_the_average_threshold_is_truncated_until_v3_4(self):
        # (100 * 8000 + 200 * 7999) / 300 = 7999.33.. so 3.4 uses 7999: 300 * 0.7999 = 239.97 -> 240; debt 240.
        legs = (leg("collateral", 100, threshold=8000), leg("collateral", 200, threshold=7999), leg("debt", 240))
        self.assertEqual(aave(*legs, release="aave-v3.4")["value"]["health_factor_wad"], str(WAD))
        # 2,399,800 * 10**18 / 240 = 9999.1666.. * 10**18, then / 10**4
        self.assertEqual(aave(*legs, release="aave-v3.5")["value"]["health_factor_wad"], "999916666666666666")

    def test_balances_round_half_up_and_later_against_the_user(self):
        # 3 scaled at index 1.5 is 4.5
        legs = (leg("collateral", 3, index=RAY * 3 // 2), leg("debt", 3, index=RAY * 3 // 2))
        got = {r: aave(*legs, release=r)["value"] for r in ("aave-v3.4", "aave-v3.5")}
        self.assertEqual([(v["total_collateral_base"], v["total_debt_base"]) for v in got.values()], [("5", "5"), ("4", "5")])
        # one unit of 18 decimals is worth less than the smallest base unit
        self.assertEqual([aave(leg("debt", 1, decimals=18), release=r)["value"]["total_debt_base"] for r in ("aave-v3.4", "aave-v3.5")], ["0", "1"])

    def test_an_unusable_price_makes_the_account_unknown(self):
        cases = {
            "price_is_zero": price("0"),
            "price_not_observed": price(None, status="unavailable"),
            "price_stale": price("1", seen="2025-12-31T22:59:59Z"),
            "price_not_known_yet": price("1", known="2026-01-01T00:00:01Z"),
        }
        for reason, bad in cases.items():
            self.assertEqual(aave(leg("collateral", 1, bad), leg("debt", 1)), {"status": "unknown", "reason": reason})
            self.assertEqual(aave(leg("collateral", 0, bad), leg("collateral", 5, bad, enabled=False))["status"], "ok")
        self.assertEqual(aave(leg("collateral", 1, price("1", seen="2025-12-31T23:00:00Z")))["status"], "ok")  # exactly at the limit

    def test_uint256(self):
        self.assertEqual(aave(leg("collateral", U256)), {"status": "unknown", "reason": "uint256_overflow"})
        self.assertEqual(aave(leg("collateral", U256 // RAY, value="1", decimals=0, threshold=1, ltv=0))["value"]["total_collateral_base"], str(U256 // RAY))
        self.assertEqual(aave(leg("collateral", U256 + 1))["status"], "refused")

    def test_a_reserve_that_cannot_exist_is_refused(self):
        self.assertEqual(aave(leg("debt", 1, index=RAY - 1))["reason"], "index_below_one")
        self.assertEqual(aave(leg("collateral", 1, threshold=1, ltv=2))["reason"], "ltv_above_threshold")
        self.assertEqual(aave(leg("debt", 1), release="aave-v2")["reason"], "unsupported_release")

    def test_seizure(self):
        q = {"release": "aave-v3.3", "base_decimals": 8, "health_factor_wad": str(96 * 10**16), "debt_to_cover": str(U256)}
        q |= {"collateral": {"balance": str(10 * 10**18), "price": str(1000 * 10**8), "decimals": 18, "bonus_bps": 10_500, "protocol_fee_bps": 1000}}
        q |= {"debt": {"balance": str(8000 * 10**6), "price": str(10**8), "decimals": 6}, "total_debt_base": str(8000 * 10**8)}
        out = answer("aave.seizure", q)["value"]
        # half of the debt: 4000. 4 units plus 5% = 4.2. The bonus is 0.2 and the protocol takes a tenth of it.
        self.assertEqual(
            (out["repaid"], out["seized"], out["protocol_fee"], out["to_liquidator"]), ("4000000000", "4200000000000000000", "20000000000000000", "4180000000000000000")
        )
        deep = answer("aave.seizure", q | {"health_factor_wad": str(95 * 10**16)})["value"]
        self.assertEqual((deep["repaid"], deep["debt_left"]), ("8000000000", "0"))
        self.assertEqual(answer("aave.seizure", q | {"health_factor_wad": str(WAD)})["value"], {"outcome": "healthy"})
        self.assertEqual(
            answer(
                "aave.seizure",
                q | {"debt_to_cover": str(3500 * 10**6), "debt": q["debt"] | {"balance": str(4000 * 10**6)}, "total_debt_base": str(4000 * 10**8), "health_factor_wad": "1"},
            )["value"],
            {"outcome": "must_not_leave_dust"},
        )
        self.assertEqual(answer("aave.seizure", q | {"release": "aave-v3.8"}), {"status": "unknown", "reason": "unsupported_release"})

    def test_seizure_rounding_by_release(self):
        q = {"base_decimals": 8, "health_factor_wad": "900000000000000000", "debt_to_cover": "20", "total_debt_base": "20"}
        q["collateral"] = {"balance": "10", "price": "1", "decimals": 0, "bonus_bps": 10_500, "protocol_fee_bps": 1000}
        q["debt"] = {"balance": "20", "price": "1", "decimals": 0}
        # 10 / 1.05 rounds to 10 half-up or up. V3.7 floors the pre-bonus collateral to 9 and takes a fee of 1.
        for release in ("aave-v3.3", "aave-v3.4", "aave-v3.5", "aave-v3.6", "aave-v3.7"):
            fee = 1 if release == "aave-v3.7" else 0
            with self.subTest(release=release):
                self.assertEqual(
                    answer("aave.seizure", q | {"release": release}),
                    {
                        "status": "ok",
                        "value": {
                            "outcome": "liquidated",
                            "repaid": "10",
                            "seized": "10",
                            "to_liquidator": str(10 - fee),
                            "protocol_fee": str(fee),
                            "debt_left": "10",
                            "collateral_left": "0",
                        },
                    },
                )
        self.assertEqual(answer("aave.seizure", q | {"release": "aave-v3.7", "base_decimals": 6})["status"], "refused")
        # A cap of 11 with a 20% bonus gives 55/6: half-up repays 9, ceiling repays 10.
        cap = q | {"collateral": q["collateral"] | {"balance": "11", "bonus_bps": 12_000, "protocol_fee_bps": 0}}
        for release, repaid in [("aave-v3.4", "9"), ("aave-v3.5", "10"), ("aave-v3.6", "10"), ("aave-v3.7", "10")]:
            self.assertEqual(answer("aave.seizure", cap | {"release": release})["value"]["repaid"], repaid)
        # 10 * 1.05 is 10.5 raw units, so V3.7 seizes 10 and V3.6 seizes 11.
        full = q | {"collateral": q["collateral"] | {"balance": "11"}, "debt": q["debt"] | {"balance": "10"}, "total_debt_base": "10"}
        self.assertEqual(answer("aave.seizure", full | {"release": "aave-v3.6"})["value"]["seized"], "11")
        self.assertEqual(answer("aave.seizure", full | {"release": "aave-v3.7"})["value"]["seized"], "10")

    def test_seizure_debt_dust_rounding_at_the_threshold(self):
        threshold = 1_000 * 10**8
        q = {"base_decimals": 8, "health_factor_wad": "900000000000000000", "debt_to_cover": "11", "total_debt_base": str(threshold + 1)}
        q["collateral"] = {"balance": str(threshold + 2), "price": "1", "decimals": 0, "bonus_bps": 10_000, "protocol_fee_bps": 0}
        q["debt"] = {"balance": str(10 * threshold + 10), "price": "1", "decimals": 1}
        # Remaining debt is one tenth of a raw base unit below the threshold; remaining collateral is one unit above it.
        self.assertEqual(answer("aave.seizure", q | {"release": "aave-v3.4"})["value"], {"outcome": "must_not_leave_dust"})
        for release in ("aave-v3.5", "aave-v3.6", "aave-v3.7"):
            self.assertEqual(answer("aave.seizure", q | {"release": release})["value"]["outcome"], "liquidated")


def comet(principal, *assets, index=10**15, base_price=10**8):
    return answer("comet.account", {"principal": str(principal), "borrow_index": str(index), "base": {"price": str(base_price), "scale": "1000000"}, "assets": list(assets)})


def asset(balance, value=10**8, scale=10**8, borrow=8 * 10**17, liquidate=85 * 10**16, keep=95 * 10**16):
    return {"balance": str(balance), "price": str(value), "scale": str(scale), "borrow_factor": str(borrow), "liquidate_factor": str(liquidate), "liquidation_factor": str(keep)}


class Comet(unittest.TestCase):
    def test_boundary_and_absorption(self):
        held = asset(100 * 10**8)
        at = comet(85 * 10**6, held)["value"]
        self.assertEqual((at["debt_value"], at["liquidation_limit"], at["liquidatable"], at["capacity"], at["absorb"]), ("8500000000", "8500000000", False, "0", None))
        past = comet(85 * 10**6 + 1, held)["value"]
        self.assertTrue(past["liquidatable"])
        self.assertEqual(past["absorb"], {"credit_value": "9500000000", "supplied": "9999999", "shortfall": "0"})
        self.assertEqual(comet(100 * 10**6, held)["value"]["absorb"]["shortfall"], "5000000")

    def test_capacity(self):
        self.assertEqual(comet(0, asset(100 * 10**8))["value"]["capacity"], "80000000")
        self.assertEqual(comet(0)["value"]["capacity"], "0")
        # At index 1.5 a debt of 1 needs principal 1, which is again a debt of 1; a debt of 2 needs principal 2, which is 3.
        # Limit 2 units of value, one unit of value per unit of debt: only 1 can be borrowed.
        tight = comet(0, asset(2, value=1, scale=1, borrow=WAD, liquidate=WAD), index=15 * 10**14, base_price=10**6)["value"]
        self.assertEqual((tight["borrow_limit"], tight["capacity"]), ("2", "1"))

    def test_zero_is_not_a_price(self):
        self.assertEqual(comet(1, asset(1, value=0)), {"status": "unknown", "reason": "price_is_zero"})
        self.assertEqual(comet(1, asset(0, value=0))["status"], "ok")
        self.assertEqual(comet(1, base_price=0)["status"], "unknown")

    def test_zero_factor(self):
        out = comet(1, asset(100 * 10**8, borrow=0, liquidate=0))["value"]
        self.assertEqual((out["borrow_limit"], out["liquidatable"], out["capacity"]), ("0", True, "0"))

    def test_a_market_that_cannot_exist_is_refused(self):
        self.assertEqual(comet(1, asset(1, borrow=2, liquidate=1)), {"status": "refused", "reason": "invalid_factor"})
        self.assertEqual(comet(1, asset(1, liquidate=WAD + 1))["reason"], "invalid_factor")
        self.assertEqual(comet(1, index=10**15 - 1)["reason"], "index_below_one")

    def test_first_safe_price(self):
        q = {"principal": "85000000", "borrow_index": str(10**15), "base": {"price": "100000000", "scale": "1000000"}, "asset": asset(100 * 10**8)}
        self.assertEqual(answer("comet.first_safe_price", q)["value"], {"outcome": "price", "price": "100000000"})
        self.assertEqual(answer("comet.first_safe_price", q | {"asset": asset(1, liquidate=0)})["value"]["outcome"], "no_price_is_enough")
        self.assertEqual(answer("comet.first_safe_price", q | {"principal": "0"})["value"]["outcome"], "no_debt")

    def test_the_first_safe_price_is_the_boundary_of_the_account(self):
        for i in range(400):
            row = vectors.case("boundary", 5 + 15 * i)["input"]
            found = answer("comet.first_safe_price", row)["value"]
            if found["outcome"] != "price":
                continue
            for value, bad in ((int(found["price"]), False), (int(found["price"]) - 1, True)):
                held = asset(0, borrow=0) | row["asset"] | {"price": str(value)}
                out = answer("comet.account", {k: row[k] for k in ("principal", "borrow_index", "base")} | {"assets": [held]})
                if value:
                    self.assertEqual(out["value"]["liquidatable"], bad, i)

    def test_interest_and_quote(self):
        curve = {"base": "10", "low": "100", "high": "1000", "kink": str(8 * 10**17)}
        q = {
            "supply_principal": "1000",
            "borrow_principal": "900",
            "supply_index": str(10**15),
            "borrow_index": str(10**15),
            "supply_curve": curve,
            "borrow_curve": curve,
            "seconds": 1000,
        }
        out = answer("comet.accrue", q)["value"]  # 90% used: 10 + 80 + 100 = 190 a second
        self.assertEqual((out["utilization"], out["borrow_index"]), (str(9 * 10**17), str(10**15 + 190)))
        sale = {
            "asset": {"price": str(2000 * 10**8), "scale": str(WAD), "liquidation_factor": str(9 * 10**17)},
            "base": {"price": str(10**8), "scale": "1000000"},
            "storefront_factor": str(5 * 10**17),
            "amount": str(1900 * 10**6),
        }
        self.assertEqual(answer("comet.quote", sale)["value"], {"collateral": str(WAD)})  # five percent off: 1900 buys one


def morpho(**change):
    q = {
        "borrow_assets": "85999999",
        "borrow_shares": str(86 * 10**12 - 10**6),
        "shares": str(86 * 10**12 - 10**6),
        "collateral": "100000000",
        "price": str(10**36),
        "lltv": str(86 * 10**16),
        "rate": "0",
        "seconds": 0,
    }
    return q | {k: v if k == "seconds" else str(v) for k, v in change.items()}


class Morpho(unittest.TestCase):
    def test_boundary(self):
        at = answer("morpho.position", morpho())["value"]
        self.assertEqual(
            (at["debt"], at["limit"], at["liquidatable"], at["headroom"], at["borrowable"], at["first_safe_price"]),
            ("85999999", "86000000", False, "1", "1", str(99_999_999 * 10**28)),
        )
        self.assertTrue(answer("morpho.position", morpho(price=int(at["first_safe_price"]) - 1))["value"]["liquidatable"])
        self.assertFalse(answer("morpho.position", morpho(price=at["first_safe_price"]))["value"]["liquidatable"])
        self.assertTrue(answer("morpho.position", morpho(price=0))["value"]["liquidatable"])  # zero is a price here
        none = answer("morpho.position", morpho(shares=0, lltv=0))["value"]
        self.assertEqual((none["debt"], none["liquidatable"], none["first_safe_price"]), ("0", False, "0"))
        self.assertIsNone(answer("morpho.position", morpho(lltv=0))["value"]["first_safe_price"])

    def test_interest(self):
        # x = 0.1: 0.1 + 0.005 + 0.000166.. on 10**18
        out = answer("morpho.position", morpho(borrow_assets=WAD, rate=10**16, seconds=10))["value"]
        self.assertEqual(out["borrow_assets"], "1105166666666666666")

    def test_liquidation_and_bad_debt(self):
        q = morpho(price=5 * 10**35)
        out = answer("morpho.liquidate", q | {"seized": "100000000"})["value"]
        # 1 / (1 - 0.3 * 0.14) = 1.04384..; the collateral is worth 50,000,000 and pays 47,900,000.0..
        self.assertEqual((out["incentive"], out["repaid_assets"], out["shares_left"], out["bad_debt_assets"]), ("1043841336116910229", "47900001", "0", "38099998"))
        self.assertEqual(answer("morpho.liquidate", morpho() | {"seized": "1"})["value"], {"outcome": "healthy"})
        self.assertEqual(answer("morpho.liquidate", q | {"seized": "0"})["value"], {"outcome": "inconsistent_input"})
        self.assertEqual(answer("morpho.liquidate", q | {"seized": "100000001"})["value"], {"outcome": "exceeds_collateral"})
        self.assertEqual(answer("morpho.liquidate", morpho(price=85 * 10**34, collateral=10**8, lltv=0) | {"seized": "100000000"})["value"]["incentive"], str(115 * 10**16))

    def test_the_loan_fits_and_one_more_does_not(self):
        seen = 0
        for i in range(500):
            q = vectors.case("loan", 12 + 15 * i)["input"] | {"seconds": 0}
            out = answer("morpho.position", q)
            if out["status"] != "ok" or out["value"]["borrowable"] == "0":
                continue
            seen += 1
            for more, bad in ((0, False), (1, True)):
                loan = int(out["value"]["borrowable"]) + more
                assets, shares = int(q["borrow_assets"]), int(q["borrow_shares"])
                new = -(-loan * (shares + 10**6) // (assets + 1))
                after = q | {"borrow_assets": str(assets + loan), "borrow_shares": str(shares + new), "shares": str(int(q["shares"]) + new)}
                self.assertEqual(answer("morpho.position", after)["value"]["liquidatable"], bad, i)
        self.assertGreater(seen, 100)

    def test_oracle_price(self):
        def side(decimals, *feeds):
            return {"assets": "1", "sample": "1", "decimals": decimals, "feeds": [{"answer": str(a), "decimals": d} for a, d in feeds]}

        # 2000 for one unit of 18 decimals in a token of 6: 2000 * 10**(36 + 6 - 18)
        self.assertEqual(answer("morpho.oracle_price", {"base": side(18, (2000 * 10**8, 8)), "quote": side(6, (10**8, 8))})["value"]["price"], str(2000 * 10**24))
        self.assertEqual(answer("morpho.oracle_price", {"base": side(18), "quote": side(6, (0, 8))})["reason"], "division_by_zero")
        self.assertEqual(answer("morpho.oracle_price", {"base": side(18, (0, 8)), "quote": side(6)})["value"]["price"], "0")

    def test_the_oracle_price_multiplies_in_the_order_of_the_contract(self):
        """price() has assets * feed 1 * feed 2, and each step can overflow. A zero that comes later does not undo it.

        A blind run against the Rust engine found this. The oracle multiplied the assets last.
        """
        big, quote = str(2**255 - 1), {"assets": "1", "sample": "1", "decimals": 8, "feeds": []}
        zero, large = {"answer": "0", "decimals": 8}, {"answer": big, "decimals": 8}
        for assets, feeds, overflows in (("3", [large, zero], True), ("3", [zero, large], False), ("0", [large, large], False), ("1", [large, zero], False)):
            out = answer("morpho.oracle_price", {"base": {"assets": assets, "sample": "1", "decimals": 6, "feeds": feeds}, "quote": quote})
            with self.subTest(assets=assets, feeds=feeds):
                self.assertEqual(out.get("reason"), "uint256_overflow" if overflows else None)
                self.assertEqual(out["status"], "unknown" if overflows else "ok")

    def test_a_feed_answer_that_the_contract_reads_as_negative_is_refused(self):
        """Chainlink returns an int256, so 2**255 and more are negative there. This comes before everything else that can be wrong."""
        limit, fine = 2**255, {"answer": "7", "decimals": 8}
        side = {"assets": "1", "sample": "1", "decimals": 8, "feeds": [fine]}
        bad = {"answer": str(limit), "decimals": 8}
        refused = {"status": "refused", "reason": "invalid_price"}

        def run(base, quote):
            return answer("morpho.oracle_price", {"base": side | {"feeds": base}, "quote": side | {"feeds": quote}})

        gone, zero = {"answer": "0", "decimals": 8, "status": "missing"}, {"answer": "0", "decimals": 8}
        for base, quote in (([bad], [fine]), ([fine], [bad]), ([gone], [bad]), ([bad, zero], [zero]), ([fine], [zero, bad])):
            with self.subTest(base=base, quote=quote):
                self.assertEqual(run(base, quote), refused)
        self.assertEqual(run([bad | {"status": "missing"}], [fine]), {"status": "unknown", "reason": "price_not_observed"}, "an answer that is not used is not judged")
        self.assertEqual(run([{"answer": str(limit - 1), "decimals": 8}], [{"answer": str(10**40), "decimals": 8}])["status"], "ok")


class Measures(unittest.TestCase):
    def test_leverage(self):
        self.assertEqual(
            answer("measure.leverage", {"collateral_value": "100", "debt_value": "80", "ltv": "0.8"})["value"],
            {"equity": "20", "ltv": "4/5", "leverage": "5", "solvent": True, "max_loop_leverage": "5"},
        )
        broke = answer("measure.leverage", {"collateral_value": "100", "debt_value": "100", "ltv": "1"})["value"]
        self.assertEqual((broke["leverage"], broke["solvent"], broke["max_loop_leverage"]), (None, True, None))
        self.assertIsNone(answer("measure.leverage", {"collateral_value": "0", "debt_value": "0", "ltv": "0"})["value"]["ltv"])

    def test_liquidation_price(self):
        first = {"units": "1000000000000000000", "decimals": 18, "threshold_bps": 8000, "price": "2000"}
        q = {"legs": [first], "debt_value": "1200"}
        self.assertEqual(answer("measure.liquidation_price", q)["value"], {"outcome": "price", "price": "1500", "fall": "1/4"})
        other = first | {"price": "1500"}
        self.assertEqual(answer("measure.liquidation_price", q | {"legs": [first, other]})["value"]["outcome"], "others_cover_the_debt")
        self.assertEqual(answer("measure.liquidation_price", q | {"legs": [first | {"threshold_bps": 0}]})["value"]["outcome"], "no_price_is_enough")
        self.assertEqual(answer("measure.liquidation_price", q | {"legs": [first, other | {"price": None}]}), {"status": "unknown", "reason": "price_unknown"})

    def test_exposure(self):
        rows = [{"group": "b", "value": "1"}, {"group": "a", "value": "0.5"}, {"group": "b", "value": "0.5"}]
        self.assertEqual(
            answer("measure.exposure", {"holdings": rows})["value"], {"total": "2", "shares": {"a": "1/4", "b": "3/4"}, "largest": "3/4", "hhi": "5/8", "effective_number": "8/5"}
        )
        for bad, reason in (({"group": None, "value": "1"}, "group_unknown"), ({"group": "a", "value": None}, "value_unknown")):
            self.assertEqual(answer("measure.exposure", {"holdings": [*rows, bad]}), {"status": "unknown", "reason": reason})
        self.assertEqual(answer("measure.exposure", {"holdings": []})["reason"], "total_is_zero")
        self.assertEqual(answer("measure.exposure", {"holdings": [{"group": "a", "value": 0.5}]})["status"], "refused")


class Cascade(unittest.TestCase):
    ONE = {"units": "10", "debt": "760", "threshold": "0.8", "bonus": "0", "close_factor": "1"}

    def run_case(self, bids, positions=None, **change):
        q = {"price": "100", "shock": "0.1", "oracle": "market", "max_rounds": 10, "positions": positions or [self.ONE], "bids": bids} | change
        return answer("stress.cascade", q)["value"]

    def test_the_first_sale_pulls_the_second_position_in(self):
        # At 90 the first owes 760 > 720 and sells 760/90 = 76/9 units: all 5 at 90, then 31/9 at 80. The price becomes 80.
        second = self.ONE | {"debt": "650"}  # safe at 90 (720), unsafe at 80 (640); it sells 650/80 = 8.125 at 80
        out = self.run_case([["80", "100"], ["90", "5"]], [self.ONE, second])
        self.assertEqual((out["status"], out["rounds"], out["last_price"], out["debt_repaid"]), ("settled", 2, "80", "1410"))
        self.assertEqual((out["proceeds"], out["units_sold"]), ("12380/9", "1193/72"))
        self.assertEqual(self.run_case([["90", "100"]], [self.ONE, second])["rounds"], 1)

    def test_a_thin_book_has_no_price(self):
        out = self.run_case([["90", "5"]])
        self.assertEqual(
            (out["status"], out["units_sold"], out["units_unsold"], out["proceeds"], out["last_price"], out["debt_without_collateral"]),
            ("book_exhausted", "5", "31/9", "450", None, None),
        )
        self.assertEqual(self.run_case([])["units_unsold"], "76/9")
        exact = self.run_case([["90", "76/9"]])
        self.assertEqual((exact["status"], exact["units_unsold"], exact["last_price"]), ("book_exhausted", "0", None))

    def test_a_frozen_feed_hides_the_fall(self):
        out = self.run_case([["50", "1000"]], oracle="frozen", shock="0.5")
        self.assertEqual((out["rounds"], out["last_price"], out["debt_left"]), (0, "100", "760"))

    def test_worthless_collateral_and_no_convergence(self):
        out = self.run_case([["1", "1"]], shock="1")
        self.assertEqual((out["status"], out["rounds"], out["debt_without_collateral"], out["last_price"]), ("settled", 0, "760", "0"))
        # Threshold 0.8 and bonus 0.3: each partial liquidation makes the ratio worse.
        spiral = self.ONE | {"bonus": "0.3", "close_factor": "0.1"}
        self.assertEqual(self.run_case([["90", "1000"]], [spiral], max_rounds=3)["status"], "not_converged")


class BreakEvenCascade(unittest.TestCase):
    Q = {"price": "120", "shock": "0", "depth_lost": "0", "oracle": "live", "close_factor": "1", "bonus": "0", "min_repay": "1", "max_rounds": 9}
    Q |= {"positions": [{"units": "10", "debt": "900", "threshold": "0.7"}], "bids": [["100", "1"]]}

    def value(self, **change):
        return answer("stress.break_even_cascade", self.Q | change)["value"]

    def test_nobody_sells_at_a_loss(self):
        out = self.value()
        self.assertEqual((out["units_sold"], out["debt_left"], out["joint_sale_shortfall"], out["oracle_price"]), ("0", "900", "800", "120"))
        out = self.value(bonus="0.2")  # break-even is exactly 100
        self.assertEqual((out["units_sold"], out["debt_repaid"], out["depth_left"], out["joint_sale_shortfall"]), ("1", "100", "0", "800"))

    def test_shock_depth_and_rounds(self):
        out = self.value(shock="0.5", depth_lost="0.5", bids=[["120", "8"], ["60", "100"]])
        # Price 60 and bids of 4 at 60 and 50 at 30: 4 units pay 240, then the price is 30 and 6 units pay 180.
        self.assertEqual((out["units_sold"], out["debt_repaid"], out["oracle_price"], out["state"]), ("10", "420", "30", "settled"))
        self.assertEqual(self.value(shock="0.5", bids=[["120", "8"], ["60", "100"]], max_rounds=1)["state"], "not_converged")

    def test_the_worst_position_goes_first_and_a_small_rest_is_closed(self):
        two = [{"units": "10", "debt": "900", "threshold": "0.7"}, {"units": "10", "debt": "1000", "threshold": "0.7"}]
        out = self.value(positions=two, bids=[["120", "5"]], close_factor="0.5", max_rounds=1)
        self.assertEqual((out["debt_repaid"], out["debt_left"]), ("600", "1300"))
        self.assertEqual(self.value(positions=[{"units": "1", "debt": "100", "threshold": "0.5"}], bids=[["120", "5"]], close_factor="0.5", min_repay="60")["debt_left"], "0")


class Shortfall(unittest.TestCase):
    """The range of what stays unpaid when the cascade has settled."""

    def value(self, positions, bids, **change):
        q = BreakEvenCascade.Q | {"positions": [dict(zip(("units", "debt", "threshold"), p, strict=True)) for p in positions], "bids": bids}
        return answer("stress.break_even_cascade", q | change)["value"]["shortfall"]

    def test_by_hand(self):
        nobody = {"accounts": 0, "debt": "0"}
        self.assertEqual(self.value([("10", "900", "0.7")], [["100", "1"]]), {"lower": "0", "worst_case": "800", "left_out": nobody})
        self.assertEqual(self.value([("10", "900", "0.7")], [["100", "10"]]), {"lower": "0", "worst_case": "0", "left_out": nobody})
        # Both need 1,150 and the bids hold 1,000. If the small one goes first, it wastes 50: 0 + 200. Otherwise 100 + 50.
        self.assertEqual(self.value([("10", "1100", "0"), ("1", "50", "0")], [["100", "10"]]), {"lower": "100", "worst_case": "200", "left_out": nobody})
        # Without a bid nothing is known about the price: only a debt without units is lost for certain.
        self.assertEqual(self.value([("10", "900", "0.7"), ("0", "5", "0.7")], []), {"lower": "5", "worst_case": "905", "left_out": nobody})
        self.assertEqual(self.value([("10", "900", "0.7"), ("3", "0", "0")], [], max_rounds=1)["left_out"], nobody)
        self.assertIsNone(self.value([("10", "500", "0.8")], [["120", "8"], ["60", "100"]], shock="0.5", max_rounds=1))

    def test_who_may_have_to_sell(self):
        def account(units, debt, threshold):
            return Account(Fraction(units), Fraction(debt), Fraction(threshold))

        deep = [[Fraction(100), Fraction(1000)]]
        for a, feed, market, forced in (
            (account(10, 900, "0.8"), 100, 200, True),  # past the limit at the feed price
            (account(10, 900, "0.8"), 200, 100, True),  # only at the market price
            (account(10, 1001, 1), 200, 200, True),  # safe at both, but the bids do not repay it
            (account(10, 1000, 1), 200, 200, False),
            (account(10, 800, "0.8"), 100, 100, False),  # exactly at the limit
        ):
            got = shortfall([a], deep, Fraction(feed), Fraction(market))["left_out"]
            self.assertEqual(got, {"accounts": int(not forced), "debt": str(0 if forced else a.debt)})

    def test_the_worst_order_is_the_worst_of_all_orders(self):
        g = Rng("orders")
        for _ in range(300):
            bids = [[Fraction(p), Fraction(g.int(1, 5))] for p in sorted({g.int(1, 20) for _ in range(g.int(0, 4))}, reverse=True)]
            sellers = [Account(Fraction(g.int(1, 9), 2), Fraction(g.int(1, 60)), Fraction(0)) for _ in range(g.int(0, 5))]

            def lost(order, bids=bids):
                book, out = [list(b) for b in bids], Fraction(0)
                for a in order:
                    out += max(Fraction(0), a.debt - sell(book, a.units)[0])
                return out

            self.assertEqual(worst_order(bids, sellers), max(map(lost, permutations(sellers))))

    def test_too_many_sellers_have_no_exact_worst_case(self):
        one = ("1", "200", "0.5")
        self.assertEqual(self.value([one] * MOST_SELLERS, [["100", "1"]])["worst_case"], str(200 * MOST_SELLERS - 100))
        many = self.value([one] * (MOST_SELLERS + 1), [["100", "1"]])
        self.assertEqual((many["lower"], many["worst_case"], many["unsupported"]), (str(100 * (MOST_SELLERS + 1)), None, "more_than_12_sellers"))
        self.assertIsNotNone(self.value([one] * MOST_SELLERS + [("0", "1", "0")], [["100", "1"]])["worst_case"])


class Frozen(unittest.TestCase):
    def test_the_answers_did_not_change_since_they_were_written_down(self):
        # The refusal of feed answers above int256 came later. Without it, every other answer is still the same.
        self.enterContext(mock.patch("dsi_eval.finance.oracle.morpho.INT256", U256))
        ranges, lines = [], []
        for row in vectors.cases("frozen-1", 2800):
            expected = vectors.expected(row)
            if row["family"] == "stress.break_even_cascade" and expected["output"]["status"] == "ok":
                ranges.append(canonical(expected["output"]["value"].pop("shortfall")))
            lines.append(canonical({"case": row, "expected": expected}))
        self.assertEqual(sha256("\n".join(lines)), FROZEN)
        self.assertEqual(sha256("\n".join(ranges)), RANGES)  # added after pull request 106, so it has a digest of its own

    def test_every_input_gives_an_answer_and_no_float(self):
        for family in FAMILIES:
            for bad in (None, [], {}, "x", 1):
                self.assertEqual(answer(family, bad)["status"], "refused", family)
        for row in vectors.cases("types", 700):
            json.loads(canonical(answer(row["family"], row["input"])), parse_float=lambda _: self.fail("a float"))
