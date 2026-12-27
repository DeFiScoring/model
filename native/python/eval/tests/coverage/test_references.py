"""The references for account health, replaced chains and revised observations. Known answers were worked out by hand."""

import unittest
from dataclasses import replace

from dsi_eval.coverage.aave import RAY, RELEASES, WAD, Leg, account, assess, exact
from dsi_eval.coverage.generate import Rng
from dsi_eval.coverage.history import current, fork_state
from dsi_eval.coverage.verification import averaged_in, boundary_account, fork_case, fork_full
from tests import legacy
from tests.coverage.cases import LEGACY, Case

ONE, OLD, NEW = 100_000_000, "v3.0", "v3.7"


def supply(scaled, threshold, **over):
    return Leg("collateral", scaled, threshold, **over)


def debt(scaled, **over):
    return Leg("debt", scaled, **over)


class Health(Case):
    def test_exactly_one_is_not_liquidatable(self):
        for v in RELEASES:
            at = account([supply(ONE, 8000), debt(80_000_000)], v)
            self.assertEqual((at.health, at.liquidatable), (WAD, False))
            self.assertTrue(account([supply(ONE, 8000), debt(80_000_001)], v).liquidatable)
            self.assertIsNone(account([supply(ONE, 8000)], v).health)

    def test_rounding_direction_of_balances(self):
        def values(release, index):
            at = {"index": index, "price": 1, "decimals": 0}
            a = account([supply(1, 5000, **at), debt(1, **at)], release)
            return a.collateral, a.debt

        # 1 unit at index 1.5 is 1.5: half up gives 2, down gives 1, up gives 2. At 1.25: 1, 1 and 2.
        half, quarter = 3 * RAY // 2, 5 * RAY // 4
        self.assertEqual(values("v3.4", half), (2, 2))
        self.assertEqual(values("v3.5", half), (1, 2))
        self.assertEqual(values("v3.4", quarter), (1, 1))
        self.assertEqual(values("v3.5", quarter), (1, 2))
        # Value 3 units at price 5 with one decimal is 1.5: debt down is 1, up is 2.
        p = {"price": 5, "decimals": 1}
        self.assertEqual(account([debt(3, **p)], "v3.4").debt, 1)
        self.assertEqual(account([debt(3, **p)], "v3.5").debt, 2)

    def test_the_average_threshold_is_cut_before_v3_5_and_not_after(self):
        # Values 1 at 50% and 2 at 99.99%: weighted 24998, average 8332.67, cut to 8332.
        legs = [supply(ONE, 5000), supply(2 * ONE, 9999), debt(ONE)]
        self.assertEqual(account(legs, OLD).average, 8332)
        self.assertEqual(account(legs, OLD).health, 2_499_600_000_000_000_000)
        self.assertEqual(account(legs, NEW).health, 2_499_800_000_000_000_000)

    def test_zero_threshold_collateral(self):
        legs, zero = [supply(100 * ONE, 8000), debt(10 * ONE)], supply(2_000_000 * ONE, 0)
        for v in RELEASES:
            self.assertEqual(account([*legs, zero], v).health, 8 * WAD, v)
        self.assertEqual(account([*legs, zero], "v3.5").collateral, 100 * ONE)
        self.assertEqual(account([*legs, zero], "v3.6").collateral, 2_000_100 * ONE)
        self.assertEqual(account([*legs, zero], "v3.6").average, 0)
        self.assertEqual(account([supply(ONE, 8000, enabled=False), debt(1)], NEW).health, 0)

    def test_equal_values_in_different_decimals_give_equal_results(self):
        for i in range(300):
            r = Rng(f"decimals:{i}")
            n, d, threshold, price = r.int(1, 10**9), r.int(1, 10**9), r.int(1, 9900), r.int(1, 10**9)

            def make(a, b, n=n, d=d, threshold=threshold, price=price):
                return [supply(n * 10**a, threshold, decimals=6 + a, price=price), debt(d * 10**b, decimals=6 + b, price=price)]

            for v in (OLD, NEW):
                self.assertEqual(account(make(0, 0), v), account(make(12, 30), v))

    def test_leg_order_never_matters_and_rounding_stays_within_its_bound(self):
        for i in range(500):
            r = Rng(f"order:{i}")
            legs = boundary_account(r)
            e = exact(legs)
            for v in RELEASES:
                self.assertEqual(account(r.shuffle(legs), v), account(legs, v))
            # v3.5+ rounds against the borrower, apart from one half-up step of at most half a unit in 10^18.
            a = account(legs, NEW)
            self.assertLessEqual((a.health * 2 - 1) * e.debt, 2 * WAD * e.weighted, "never flatters")
            if e.liquidatable and (e.debt - e.weighted) * WAD > e.debt:
                self.assertTrue(a.liquidatable, "an account clearly below one is found")

    def test_health_moves_the_right_way(self):
        for i in range(500):
            r = Rng(f"monotone:{i}")
            legs = boundary_account(r)
            before, more = account(legs, NEW).health, r.int(1, 10**9)
            first, owed = legs[0], legs[-1]
            better = [replace(first, scaled=first.scaled + more), replace(first, price=first.price + more), replace(first, threshold=min(10_000, first.threshold + 50))]
            for leg in better:
                self.assertGreaterEqual(account([leg, *legs[1:]], NEW).health, before)
            self.assertLessEqual(account([*legs[:-1], replace(owed, scaled=owed.scaled + more)], NEW).health, before)
            self.assertGreaterEqual(account([*legs, supply(more, r.int(0, 9900))], NEW).health, before, "extra collateral")

    def test_before_v3_5_extra_collateral_can_lower_the_health_factor(self):
        # 1000000 at 80% covers a debt of 800000. Adding 100 at 1% gives an average of 7999.21, cut to 7999,
        # and 1000100 x 79.99% = 799980 no longer covers the debt.
        legs = [supply(1_000_000, 8000), debt(800_000)]
        more = [*legs, supply(100, 100)]
        self.assertEqual(account(legs, OLD).health, WAD)
        self.assertTrue(account(more, OLD).liquidatable)
        self.assertFalse(account(more, NEW).liquidatable)
        self.assertFalse(exact(more).liquidatable)

    def test_large_numbers_are_exact_and_overflow_is_refused(self):
        big, whole = 2**128 - 1, {"decimals": 0, "price": 1}
        self.assertEqual(account([supply(big, 10_000, **whole), debt(big, **whole)], NEW).health, WAD)
        self.fails("uint256_overflow", account, [supply(2**255, 8000)], NEW)
        self.fails("uint256_overflow", account, [supply(big, 8000), debt(1), supply(2**200, 1)], NEW)
        # Each leg fits here, and only the weighted sum does not. Python has no limit of its own.
        half = supply(2**165, 10_000, decimals=0, price=2**77)
        self.assertEqual(account([half], NEW).collateral, 2**242)
        self.fails("uint256_overflow", account, [half, half], NEW)
        bad = [
            (supply(-1, 1), "leg"),
            (supply(1.0, 1), "leg"),
            (supply(True, 1), "leg"),
            (supply(1, 10_001), "threshold"),
            (supply(1, 1, price=0), "price"),
            (supply(1, 1, index=0), "leg"),
            (supply(1, 1, decimals=1.5), "decimals"),
            (supply(1, 1, decimals=37), "decimals"),
            (Leg("other", 1), "leg"),
        ]
        for leg, code in bad:
            self.fails(code, account, [leg], NEW)
        self.fails("unknown_release", account, [], "v9")
        self.assertEqual(account([supply(10**20, 8000), debt(1)], NEW).health, 8 * 10**37)


class Prices(Case):
    LEGS = (supply(ONE, 8000), debt(ONE))

    def run_with(self, second, at=1000, max_age_s=60):
        return assess(self.LEGS, [self.price(), second], NEW, at=at, max_age_s=max_age_s)

    @staticmethod
    def price(**over):
        return {"value": ONE, "observed": 990, "known": 995, **over}

    def test_missing_stale_and_future_prices_withhold_the_whole_account(self):
        self.assertEqual(self.run_with(self.price())["account"].health, 8 * WAD // 10)
        self.assertEqual(self.run_with(self.price(observed=940))["status"], "computed")
        for price, reason in [
            (None, "missing"),
            (self.price(observed=939), "stale"),
            (self.price(known=1001), "not_yet_known"),
            (self.price(observed=1001, known=1001), "not_yet_known"),
            (self.price(observed=996), "known_before_observed"),
        ]:
            self.assertEqual(self.run_with(price), {"status": "withheld", "gaps": [{"leg": 1, "reason": reason}]})
        self.fails("price", self.run_with, self.price(value=0))
        for t in (None, float("nan"), "990", 990.5, True):
            self.assertEqual(self.run_with(self.price(observed=t))["gaps"][0]["reason"], "untimed")
            self.assertEqual(self.run_with(self.price(known=t))["gaps"][0]["reason"], "untimed")
            self.fails("time", self.run_with, self.price(), at=t)
            self.fails("time", self.run_with, self.price(), max_age_s=t)
        self.fails("leg", assess, self.LEGS, [self.price()], NEW, at=1000, max_age_s=60)


def h(number, name):
    return {"number": number, "hash": name}


class History(Case):
    def test_chain_replacement_at_below_and_above_the_held_tip(self):
        stored = [h(1, "a1"), h(2, "a2"), h(3, "a3")]

        def at(served, head, finalized):
            return fork_state(stored=stored, source={x["number"]: x for x in served}.get, head=head, finalized=finalized)

        a1, a2, a3 = stored
        self.assertEqual(at([*stored, h(4, "a4")], 4, 1), {"kind": "same", "ancestor": 3})
        self.assertEqual(at([a1, a2, h(3, "b3")], 3, 2), {"kind": "replaced", "ancestor": 2, "first_replaced": 3})
        self.assertEqual(at([a1, a2, h(3, "b3")], 3, 3)["kind"], "finalized_replaced")
        self.assertEqual(at([a1, h(2, "b2")], 2, 1), {"kind": "replaced", "ancestor": 1, "first_replaced": 2})
        self.assertEqual(at([a1, a2], 2, 3)["kind"], "finalized_replaced", "the source lost a finalized block")
        self.assertEqual(at(stored, 2, 1), {"kind": "replaced", "ancestor": 2, "first_replaced": 3}, "a header above the head does not count")
        self.assertEqual(at([h(1, "b1"), h(2, "b2"), h(3, "b3")], 3, 1)["reason"], "older_than_held")
        self.assertEqual(at([a1, a3], 3, 1)["reason"], "source_has_no_header")
        self.assertEqual(at([a1, h(2, "b2"), a3], 3, 1)["reason"], "source_contradicts_itself")

    def test_late_revisions(self):
        d = [{"value": "100", "known": 1, "revision": 1}, {"value": "101", "known": 2, "revision": 2}, {"value": "100", "known": 3, "revision": 1}]
        bare = [{k: x[k] for k in ("value", "known")} for x in d]
        for order in (d, d[::-1]):
            self.assertEqual(current(order, 9), {"status": "known", "value": "101"})
        self.assertEqual(current(d, 1)["value"], "100")
        self.assertEqual(current(d, 0)["status"], "missing")
        self.assertEqual(current(bare, 9), {"status": "ambiguous", "readings": ["100", "101"]})
        self.assertEqual(current(bare, 2), {"status": "known", "value": "101"})
        self.assertEqual(current([d[0], {**d[0], "value": "7"}], 9)["status"], "conflict")
        tied = [{"value": "100", "known": 1}, {"value": "101", "known": 1}]
        mixed = [{"value": "101", "known": 1, "revision": 2}, {"value": "100", "known": 2}]
        for x in (tied, tied[::-1], mixed, mixed[::-1]):
            self.assertEqual(current(x, 9), {"status": "ambiguous", "readings": ["100", "101"]})

    def test_generated_forks_agree_with_how_they_were_built(self):
        for i in range(500):
            c = fork_case(Rng(f"fork:{i}"))
            s = fork_full(c)
            split = max(x["number"] for x in c["source"] if x["hash"].startswith("a"))
            tip = c["stored"][-1]["number"]
            want = "same" if split == tip else "finalized_replaced" if split + 1 <= c["finalized"] else "replaced"
            self.assertEqual((s["kind"], s["ancestor"]), (want, split))


def _big(n):
    return {"$big": str(n)}


def _old_leg(leg):
    out = {"side": leg.side, "scaled": _big(leg.scaled), "index": _big(leg.index), "decimals": leg.decimals, "price": _big(leg.price)}
    return {**out, "lt": leg.threshold, "enabled": leg.enabled} if leg.side == "collateral" else out


@unittest.skipUnless(legacy.available(), "the JavaScript reference needs Node and npm ci")
class AgainstLegacy(Case):
    def test_every_release_gives_the_same_account(self):
        drawn = [(boundary_account(Rng(f"legacy:{i}")), v) for i in range(150) for v in RELEASES]
        calls = [{"module": f"{LEGACY}/verification/aave.mjs", "export": "account", "args": [[_old_leg(x) for x in legs], v]} for legs, v in drawn]
        for (legs, v), answer in zip(drawn, legacy.call(calls), strict=True):
            a, o = account(legs, v), answer["ok"]
            want = (o["collateral"], o["debt"], o["average"], o["hf"], o["liquidatable"])
            self.assertEqual((_big(a.collateral), _big(a.debt), _big(a.average), None if a.health is None else _big(a.health), a.liquidatable), want)

    def test_the_lending_module_agrees_on_every_release_it_supports(self):
        """The module of #112, which another person wrote. Its Rust port has to pass the same comparison."""
        base = "src/domain/lending"
        profiles = legacy.call([{"module": f"{base}/profiles.mjs", "export": "PROFILES"}])[0]["ok"]
        self.assertGreaterEqual(len(profiles), 5)
        accounts = [boundary_account(Rng(f"module:{i}")) for i in range(400)]
        snapshot = {
            "schema": "dsi-lending-snapshot/1", "as_of": "2026-01-01T00:00:00Z", "base_currency": {"symbol": "SYNTH", "decimals": 8},
            "max_price_age_seconds": 3600, "accounts": [{"account_id": f"a{i:03}", "legs": [_lending_leg(k, x) for k, x in enumerate(legs)]} for i, legs in enumerate(accounts)],
        }  # fmt: skip
        checked = {a["id"] if "id" in a else a["account_id"]: a for a in legacy.one(f"{base}/position.mjs", "validateSnapshot", snapshot)}
        for name, profile in profiles.items():
            calls = [{"module": f"{base}/position.mjs", "export": "fixedAccount", "args": [checked[f"a{i:03}"]["legs"], profile]} for i in range(len(accounts))]
            for legs, answer in zip(accounts, legacy.call(calls), strict=True):
                mine, o = account(legs, name.replace("aave-", "")), answer["ok"]
                self.assertEqual([_big(x) for x in (mine.collateral, mine.debt, mine.average, mine.health)], [o["collateral"], o["debt"], o["avgLt"], o["hf"]], name)


def _lending_leg(i, leg):
    seen = "2025-12-31T23:59:00Z"
    price = {"status": "observed", "value": str(leg.price), "observed_at": seen, "known_at": seen, "source_id": "synthetic:oracle"}
    out = {"leg_id": f"l{i}", "side": leg.side, "decimals": leg.decimals, "scaled_balance": str(leg.scaled), "index_ray": str(leg.index), "price": price}
    return {**out, "liquidation_threshold_bps": leg.threshold, "ltv_bps": 0, "enabled_as_collateral": True} if leg.side == "collateral" else out


class FirstRevision(Case):
    def test_a_zero_threshold_in_the_average_hides_the_real_health(self):
        # 100 at 80% and 2,000,000 at 0% average to 0.39 basis points, which is cut to 0.
        legs = [supply(100 * ONE, 8000), supply(2_000_000 * ONE, 0), debt(10 * ONE)]
        self.assertEqual(averaged_in(legs), 0)
        self.assertEqual(averaged_in([legs[0], legs[2]]), 8 * WAD)
