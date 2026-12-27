import json
import random
import subprocess
import sys
import unittest
from fractions import Fraction

from dsi_eval.core.canonical import digest, pretty
from dsi_eval.coverage.generate import QUERY, SCENARIOS, SOURCE, Rng, row, snapshot
from dsi_eval.coverage.shares import COHORTS, coverage, ratio
from dsi_eval.coverage.snapshot import parse_snapshot
from tests import legacy
from tests.coverage.cases import BTC, LEGACY, LEGACY_TESTS, Case, cap, hand_cases, snap


def view(cohort):
    if cohort["status"] == "withheld":
        return {"withheld": cohort["reason"]}
    return {"shares": [s["share"]["exact"] for s in cohort["scenarios"]]}


class HandCases(Case):
    def test_each_hand_case(self):
        found = hand_cases()
        self.assertEqual(len(found), 18)
        for c in found:
            with self.subTest(c["id"]):
                got = coverage(snap(*c["rows"]), {**QUERY, **c["query"]})["cohorts"]
                for name in ("native", "all", "without_claims"):
                    if name in c:
                        self.assertEqual(view(got[name]), c[name])
                if "at_most" in c:
                    self.assertEqual([s["at_most"]["exact"] for s in got["native"]["scenarios"]], c["at_most"])
                if "assets" in c:
                    self.assertEqual(got["native"]["assets"], c["assets"])


class Inputs(Case):
    def test_bad_decimals_are_refused(self):
        bad = ["", " ", "-3", "+3", "NaN", "Infinity", "1e9", "0x10", "1,000", "01", ".5", "5.", "1.0000000000000000001", "9" * 41, 5, None]
        # Python reads these as numbers, or matches `$` before a line feed.
        bad += ["1_000", "\u0665", "5\n", " 5", 5.0, True, b"5"]
        for value in bad:
            with self.subTest(repr(value)):
                self.refuses(snap(row(1, **cap(value))), "bad_decimal")

    def test_inputs_that_cannot_support_the_calculation_are_refused(self):
        cases = [
            ({"market_cap": None}, "bad_market_cap"),
            ({"market_cap": {"status": "missing"}}, "missing_field"),
            ({"market_cap": {"status": "missing", "reason": ""}}, "missing_needs_reason"),
            ({"market_cap": {"status": "missing", "reason": "x", "value": "0"}}, "unknown_field"),
            ({"asset_id": ""}, "bad_identity"),
            ({"asset_id": "SYN:A"}, "bad_identity"),
            ({"asset_id": "a b"}, "bad_identity"),
            ({"asset_id": "a\n"}, "bad_identity"),
            ({"home_network": "Unknown"}, "bad_identity"),
            ({"home_network": "unknown"}, "family_without_network"),
            ({"asset_class": "Native_L1"}, "bad_asset_class"),
            ({"asset_class": ["native_l1"]}, "bad_asset_class"),
            ({"asset_class": "wrapped"}, "claim_needs_underlying"),
            ({"asset_class": "wrapped", "represents": "syn:asset-1"}, "claim_needs_underlying"),
            ({"represents": "syn:x"}, "unexpected_underlying"),
            ({"effective_at": "2026-02-30T00:00:00Z"}, "bad_time"),
            ({"effective_at": "yesterday"}, "bad_time"),
            ({"first_known_at": "2025-12-31T00:00:00Z"}, "known_before_effective"),
            ({"effective_at": "2025-12-01T00:00:00Z", "first_known_at": "2025-12-02T00:00:00Z"}, "known_before_retrieved"),
            ({"revision": 0}, "bad_revision"),
            ({"revision": True}, "bad_revision"),
            ({"revision": 2**53}, "bad_revision"),
            ({"rank": 1.5}, "bad_rank"),
            ({"rank": True}, "bad_rank"),
            ({"source_id": "other"}, "unknown_source"),
            ({"source_id": []}, "unknown_source"),
            ({"surprise": 1}, "unknown_field"),
        ]
        for over, code in cases:
            with self.subTest(over=over):
                self.refuses(snap(row(1, **over)), code)
        self.refuses(snap(row(1), row(1)), "duplicate_observation")
        self.refuses(snap(row(1), row(1, **cap("9"))), "duplicate_observation")
        self.refuses(snap(row(1), row(1, revision=1.0)), "duplicate_observation")
        self.refuses(snap(row(1), row(2, family="other")), "network_has_two_families")
        self.refuses(snap(), "empty_snapshot")
        self.refuses(snap(row(1), currency="EUR"), "bad_currency")
        self.refuses(snap(row(1), sources=[SOURCE, SOURCE]), "duplicate_source")
        self.refuses(snap(row(1), sources=[{**SOURCE, "rights": "free"}]), "bad_source")
        self.refuses(None, "bad_schema")

    def test_a_refusal_does_not_repeat_the_input(self):
        error = self.refuses(snap(row(1, **cap("secret-value"), asset_id="syn:secret")), "bad_decimal")
        self.assertNotIn("secret", str(error))

    def test_queries_are_checked_and_a_misspelled_network_is_reported(self):
        s = snap(row(1), row(2, **BTC))
        cases = [
            ({"known_by": "2026-01-01T00:00:00Z"}, "known_by_before_as_of"),
            ({"max_age_s": None}, "bad_max_age"),
            ({"max_age_s": True}, "bad_max_age"),
            ({"max_age_s": -1}, "bad_max_age"),
            ({"top_n": 0}, "bad_top_n"),
            ({"top_n": True}, "bad_top_n"),
            ({"scenarios": []}, "no_scenarios"),
            ({"scenarios": [SCENARIOS[0], SCENARIOS[0]]}, "bad_scenario"),
            ({"scenarios": [{"id": "x", "networks": ["unknown"], "families": []}]}, "bad_scenario"),
            ({"scenarios": [{"id": "x", "networks": "bitcoin", "families": []}]}, "bad_scenario"),
        ]
        for query, code in cases:
            with self.subTest(query=query):
                self.refuses(s, code, **query)
        self.fails("bad_query", coverage, s, None)
        found = coverage(s, {**QUERY, "scenarios": [{"id": "x", "networks": ["bitcoinn"], "families": []}]})
        self.assertEqual(found["cohorts"]["all"]["scenarios"][0]["absent_names"], ["bitcoinn"])
        self.assertEqual(coverage(s, {**QUERY, "top_n": 3})["cohorts"]["all"]["reason"], "fewer_assets_than_requested")

    def test_odd_input_types_are_refused_with_a_stated_error(self):
        one = snap(row(1))
        odd = [
            (5, "bad_schema"),
            ([], "bad_schema"),
            ({**one, "rows": None}, "empty_snapshot"),
            ({**one, "rows": "rows"}, "empty_snapshot"),
            (snap(None), "bad_row"),
            (snap([]), "bad_row"),
            (snap("x"), "bad_row"),
            (snap(row(1), None, None), "bad_row"),
            (snap(row(1, rank=None)), "bad_rank"),
            (snap(row(1, represents=None)), "unexpected_underlying"),
            (snap(row(1, asset_id={"a": 1})), "bad_identity"),
            (snap(row(1, market_cap=[])), "bad_market_cap"),
            (snap(row(1), sources=[None]), "bad_source"),
            (snap(row(1), sources=[{**SOURCE, "raw_sha256": [SOURCE["raw_sha256"]]}]), "bad_source"),
            (snap(row(1), sources=[{**SOURCE, "raw_sha256": "0" * 64 + "\n"}]), "bad_source"),
            (snap(row(1), sources=[{**SOURCE, "retrieved_at": 5}]), "bad_time"),
        ]
        for i, (value, code) in enumerate(odd):
            with self.subTest(i):
                self.refuses(value, code)
        self.refuses(one, "unknown_query_field", topN=1)
        self.refuses(one, "bad_scenario", scenarios=[None, SCENARIOS[0]])

    def test_parsing_does_not_depend_on_key_order(self):
        a = row(1)
        self.assertEqual(parse_snapshot(snap(a)).digest, parse_snapshot(snap(dict(reversed(a.items())))).digest)


class Results(Case):
    def test_names_of_object_internals_are_ordinary_data(self):
        rows = [row(1, **cap("1"), home_network="constructor", family="__class__".strip("_")), row(2, **cap("3"))]
        r = coverage(snap(*rows), {**QUERY, "scenarios": [{"id": "x", "networks": ["constructor"], "families": []}]})
        self.assertEqual(r["cohorts"]["all"]["scenarios"][0]["share"]["exact"], "1/4")

    def test_ranks_never_change_a_share_and_contradictions_are_listed(self):
        def run(a, b, c):
            return coverage(snap(row(1, **cap("9"), rank=a), row(2, **cap("5"), rank=b), row(3, **cap("5"), rank=c)), QUERY)

        cases = [((1, 2, 2), []), ((1, 2, 3), []), ((1, 3, 2), []), ((2, 1, 3), ["syn:asset-1"]), ((1, 1, 2), ["syn:asset-2"])]
        for ranks, want in cases:
            self.assertEqual(run(*ranks)["rank_conflicts"], want, ranks)
        self.assertEqual(run(1, 2, 2)["cohorts"], run(2, 1, 3)["cohorts"])

    def test_every_rank_conflict_is_listed_against_the_lowest_better_cap(self):
        def conflicts(*pairs):
            return coverage(snap(*(row(i, **cap(v), rank=rank) for i, (rank, v) in enumerate(pairs))), QUERY)["rank_conflicts"]

        self.assertEqual(conflicts((1, "5"), (2, "10"), (3, "7")), ["syn:asset-1", "syn:asset-2"])
        self.assertEqual(conflicts((1, "9"), (2, "8"), (3, "7")), [])
        self.assertEqual(conflicts((1, "9"), (1, "5"), (2, "7")), ["syn:asset-1", "syn:asset-2"])

    def test_a_row_that_nobody_knew_yet_changes_nothing(self):
        late = {"effective_at": "2026-06-01T00:00:00Z", "first_known_at": "2026-06-01T00:00:00Z"}
        q = {**QUERY, "scenarios": [{"id": "x", "networks": ["bitcoin"], "families": []}]}
        before = coverage(snap(row(1)), q)
        after = coverage(snap(row(1), row(2, **BTC, **late), row(1, family="renamed", revision=2, **late)), q)
        self.assertEqual(after["cohorts"], before["cohorts"])
        self.assertEqual(after["cohorts"]["all"]["scenarios"][0]["absent_names"], ["bitcoin"])

    def test_claims_whose_underlying_asset_is_absent_are_listed(self):
        def run(represents):
            return coverage(snap(row(1), row(2, asset_class="wrapped", represents=represents)), QUERY)["claims_without_underlying"]

        self.assertEqual(run("syn:asset-1"), [])
        self.assertEqual(run("syn:elsewhere"), ["syn:asset-2"])

    def test_the_result_carries_its_provenance_and_grants_nothing(self):
        r = coverage(snap(row(1), sources=[SOURCE, {**SOURCE, "id": "unused", "rights": "restricted"}]), QUERY)
        self.assertEqual(r["sources"], [SOURCE])
        self.assertIs(r["admits_network"], False)
        self.assertEqual(r["purpose"], "research")
        self.assertIs(r["may_publish_figures"], True)
        for rights in ("unreviewed", "restricted"):
            self.assertIs(coverage(snap(row(1), sources=[{**SOURCE, "rights": rights}]), QUERY)["may_publish_figures"], False)
        late = coverage(snap(row(1), row(2, first_known_at="2026-02-01T00:00:00Z")), QUERY)
        self.assertEqual(late["not_yet_known"], ["syn:asset-2"])
        for word in ("score", "grade", "probability"):
            self.assertNotIn(word, pretty(r))

    def test_which_row_is_in_force_at_the_boundary(self):
        def share(*rows, **query):
            c = coverage(snap(row(1, **cap("5")), *rows), {**QUERY, **query})["cohorts"]["native"]
            return c.get("reason") or c["scenarios"][0]["share"]["exact"]

        def b(value, **over):
            return row(2, **BTC, **cap(value), **over)

        second = {"effective_at": "2026-01-02T00:00:01Z", "first_known_at": "2026-01-02T00:00:01Z"}
        day_two = {"effective_at": "2026-01-02T00:00:00Z", "first_known_at": "2026-01-02T00:00:00Z"}
        self.assertEqual(share(b("3"), b("15", **second)), "5/8", "a state after as_of is not used, even when it is known")
        self.assertEqual(share(b("3", revision=7), b("15", **day_two)), "1/4", "a newer state beats a higher revision")
        self.assertEqual(share(b("3"), max_age_s=86400), "5/8", "exactly the maximum age is still fresh")
        self.assertEqual(share(b("3"), max_age_s=86399), "missing_market_cap")
        self.assertEqual(share(b("3"), top_n=2), "5/8", "the cut can equal the number of assets")

    def test_ratios_round_half_to_even(self):
        self.assertEqual(ratio(2, 6), {"exact": "1/3", "decimal": "0.333333333333"})
        self.assertEqual(ratio(1, 2 * 10**12)["decimal"], "0.000000000000")
        self.assertEqual(ratio(3, 2 * 10**12)["decimal"], "0.000000000002")
        self.assertEqual(ratio(3, 4 * 10**12)["decimal"], "0.000000000001")
        self.assertEqual(ratio(5, 5)["exact"], "1/1")
        self.assertEqual(ratio(0, 5), {"exact": "0/1", "decimal": "0.000000000000"})

    def test_the_published_reference_digest(self):
        """docs/network-coverage/findings.md, 10,000 generated rows."""
        self.assertEqual(coverage(snapshot("bench:10000", 10000), QUERY)["digest"], "ebf5b2601dde467213f1d7062ea7edd34f9d55c66d95ac871ad54c9348c614ad")


def hundred_times(r):
    if r["market_cap"]["status"] == "missing":
        return r
    whole, _, part = r["market_cap"]["value"].partition(".")
    return {**r, **cap(str(int(whole + part.ljust(2, "0"))))}


class Properties(Case):
    def test_properties_hold_on_generated_snapshots(self):
        computed = 0
        for i in range(400):
            s = snapshot(f"prop:{i}", 1 + i % 30, missing=0 if i % 4 else 5, revisions=30)
            r = coverage(s, QUERY)
            self.assertEqual(coverage({**s, "rows": Rng(f"order:{i}").shuffle(s["rows"])}, QUERY)["digest"], r["digest"], "row order")
            for name in COHORTS:
                computed += self._cohort(r["cohorts"][name])
            # The same units everywhere cancel: a hundred times every cap changes no ratio.
            self.assertEqual(coverage({**s, "rows": [hundred_times(x) for x in s["rows"]]}, QUERY)["cohorts"], r["cohorts"])
        self.assertGreater(computed, 900)

    def _cohort(self, c):
        if c["status"] != "computed":
            return 0
        shares = [Fraction(s["share"]["exact"]) for s in c["scenarios"]]
        for share, s in zip(shares, c["scenarios"], strict=True):
            self.assertTrue(0 <= share <= Fraction(s["at_most"]["exact"]) <= 1)
        self.assertLessEqual(shares[1], shares[2], "adding a family never lowers a share")
        self.assertEqual(sum(Fraction(f["share"]["exact"]) for f in c["families"]), 1)
        return 1

    def test_a_later_correction_never_changes_what_was_known_earlier(self):
        for i in range(100):
            s = snapshot(f"late:{i}", 12)
            before, old = coverage(s, QUERY), s["rows"][i % len(s["rows"])]
            more = {**s, "rows": [*s["rows"], {**old, **cap("123456789"), "revision": 9, "first_known_at": "2026-01-03T00:00:01Z"}]}
            after = coverage(more, QUERY)
            self.assertEqual(after["cohorts"], before["cohorts"])
            self.assertEqual(after["rows_digest"], before["rows_digest"])
            self.assertNotEqual(after["snapshot_digest"], before["snapshot_digest"])
            self.assertNotEqual(coverage(more, {**QUERY, "known_by": "2026-01-04T00:00:00Z"})["rows_digest"], before["rows_digest"])

    def test_the_separate_reference_agrees_on_every_case(self):
        """reference.py was written on its own and shares no code with this package. It runs alone, in another process."""
        jobs = [
            {"snapshot": snap(*c["rows"]), "query": {**QUERY, **c["query"]}}
            for c in hand_cases()
            if not c["query"].get("top_n") and c["id"] not in ("stale-cap", "unclassified-asset")
        ]
        for i in range(600):
            jobs.append({"snapshot": snapshot(f"py:{i}", 1 + i % 50, missing=0 if i % 5 else 4, revisions=25), "query": QUERY})
        argv = [sys.executable, "-I", str(LEGACY_TESTS / "reference.py")]
        run = subprocess.run(argv, input=json.dumps(jobs), capture_output=True, text=True, check=True, env={})
        for i, (job, want) in enumerate(zip(jobs, json.loads(run.stdout), strict=True)):
            got = coverage(job["snapshot"], job["query"])["cohorts"]
            for name, expected in want.items():
                self.assertEqual(self._fields(got[name]), expected, f"{i} {name}")

    @staticmethod
    def _fields(c):
        if c["status"] == "withheld":
            return {"reason": c["reason"]}
        return {"scenarios": [{k: v for k, v in s.items() if k != "absent_names"} for s in c["scenarios"]]}


@unittest.skipUnless(legacy.available(), "the JavaScript reference needs Node and npm ci")
class AgainstLegacy(Case):
    def test_generated_snapshots_and_results_are_the_same(self):
        r = random.Random(125)  # noqa: S311
        jobs = []
        for i in range(150):
            options = {"missing": r.choice([0, 5, 20]), "revisions": r.choice([0, 30])}
            s = snapshot(f"legacy:{i}", r.randint(1, 60), **options)
            for x in s["rows"]:
                if r.random() < 0.3:
                    x["rank"] = r.randint(1, 20)
                if i % 3 == 0:
                    x.update(cap(str(r.randint(0, 9))))  # many equal caps, for ties
                if r.random() < 0.02:
                    x["asset_class"] = "unknown"
                    x.pop("represents", None)
            query = {**QUERY, "max_age_s": r.choice([172800, 0]), "known_by": r.choice([QUERY["known_by"], "2026-01-05T00:00:00Z"])}
            if r.random() < 0.6:
                query["top_n"] = r.randint(1, 40)
            jobs.append((s, query))
        answers = legacy.call({"module": f"{LEGACY}/coverage.mjs", "export": "coverage", "args": list(job)} for job in jobs)
        for job, answer in zip(jobs, answers, strict=True):
            self.assertEqual(coverage(*job), answer["ok"])
        reasons = {c.get("reason") for a in answers for c in a["ok"]["cohorts"].values()}
        self.assertLessEqual({"missing_market_cap", "tie_at_cutoff", "rank_needs_every_cap", "unknown_asset_class", "fewer_assets_than_requested"}, reasons)

    def test_the_generator_gives_the_same_snapshots(self):
        for i in range(5):
            mine = snapshot(f"g:{i}", 40, missing=10, revisions=30)
            theirs = legacy.one(f"{LEGACY}/generate.mjs", "snapshot", f"g:{i}", 40, {"missing": 10, "revisions": 30})
            self.assertEqual(digest(mine), digest(theirs))

    def test_the_same_inputs_are_refused_with_the_same_code(self):
        r = random.Random(7)  # noqa: S311
        values = [None, "", "x", "X", 0, 1, 2, 1.5, "unknown", [], {}, "2026-01-05T00:00:00Z", "wrapped", {"status": "missing"}, {"status": "observed", "value": "01"}]
        jobs = []
        for i in range(400):
            s = json.loads(json.dumps(snapshot(f"bad:{i}", 3)))
            target = r.choice([s, s["sources"][0], *s["rows"], *s["rows"]])
            key = r.choice([*target, "extra"])
            if r.random() < 0.15:
                target.pop(key, None)
            else:
                target[key] = r.choice(values)
            jobs.append([s, QUERY])
        answers = legacy.call({"module": f"{LEGACY}/coverage.mjs", "export": "coverage", "args": job} for job in jobs)
        codes = set()
        for i, (job, answer) in enumerate(zip(jobs, answers, strict=True)):
            with self.subTest(i):
                if "ok" in answer:
                    self.assertEqual(coverage(*job), answer["ok"])
                else:
                    self.fails(answer["error"]["code"], coverage, *job)
                    codes.add(answer["error"]["code"])
        self.assertGreater(len(codes), 12)
