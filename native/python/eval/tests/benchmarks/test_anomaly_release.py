"""The release limits of the anomaly classifier. The runs here are written by the test, so nothing about the classifier follows from a pass."""

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from dsi_eval.benchmarks.anomaly_release import CRITERIA, SCORES, judge, main
from dsi_eval.benchmarks.anomaly_run import check, expected
from dsi_eval.core.canonical import loads, sealed
from tests.benchmarks.test_anomaly_run import log

ACCEPTED = loads(SCORES.read_bytes())
LIMITS = loads(CRITERIA.read_bytes())
REPORTS = {f"{s}.{m}": d for s, row in expected()[0].items() for m, d in row["reports"].items()}
RUN = check(log(), revision="r", toolchain="t", seconds=90)


class Release(unittest.TestCase):
    def judged(self, change=None, summary=RUN, limits=LIMITS, reports=REPORTS):
        scores = copy.deepcopy(ACCEPTED)
        if change:
            change({name: s["families"] for name, s in scores["sets"].items()})
        return judge(summary, scores, ACCEPTED, limits, reports)

    def test_the_version_of_today(self):
        r = self.judged()
        self.assertEqual((r["status"], r["problems"], sealed(r)), ("met_pending_decision", [], True))
        self.assertEqual(r["open"], ["criteria_not_accepted_by_owner", "sets_are_known_to_the_builders", "no_real_incident_was_tested"])
        gates = {g["metric"]: g for g in r["gates"]}
        self.assertEqual(
            {k: (g["measured"]["families_passed"], g["measured"]["families"]) for k, g in gates.items()}, {"found": (92, 94), "reported_right": (70, 80), "false_alarm": (120, 122)}
        )
        self.assertEqual({k: g["measured"]["ci95"] for k, g in gates.items()}, {"found": [0.9257, 0.9941], "reported_right": [0.785, 0.9307], "false_alarm": [0.0045, 0.0578]})
        self.assertEqual(gates["found"]["families_not_clean"], ["evaluation/every_feed_dark", "evaluation/reorg_one_report"])
        self.assertEqual(gates["false_alarm"]["families_not_clean"], ["fourth/quiet_random_gaps", "fourth/random_gaps_then_outage"])
        self.assertEqual(r["revision"], "r")
        self.assertEqual((r["false_alarm_ticks"], r["longest_delay_ticks"]), ([20, 83672], 21))

    def test_nobody_can_read_it_as_a_release(self):
        r = self.judged(limits={**LIMITS, "status": "accepted"})
        self.assertEqual((r["status"], r["open"]), ("met_pending_decision", ["sets_are_known_to_the_builders", "no_real_incident_was_tested"]))

    def test_one_family_that_got_worse_is_named_though_the_averages_hold(self):
        def change(sets):
            sets["third"]["error_near_zero"][0] = [3, 4]
            sets["fourth"]["pow_chain_halts"][1] = [4, 5]
            sets["confirmation"]["late_movers"][2][0] = 1
            del sets["dev"]["dark"]

        r = self.judged(change)
        wanted = ["false_alarm:confirmation/late_movers", "family_missing:dev/dark", "found:third/error_near_zero", "reported_right:fourth/pow_chain_halts"]
        self.assertEqual((r["status"], r["problems"]), ("not_met", [f"worse_than_accepted:{w}" for w in wanted]))

    def test_better_or_only_quieter_is_not_worse(self):
        def change(sets):
            sets["evaluation"]["every_feed_dark"][0] = [10, 10]
            sets["fourth"]["quiet_random_gaps"][1] = [0, 0]
            sets["fourth"]["quiet_random_gaps"][2][0] = 0

        self.assertEqual(self.judged(change)["problems"], [])

    def test_incidents_that_disappear_from_a_family(self):
        self.assertEqual(self.judged(lambda s: s["third"]["error_near_zero"].__setitem__(0, [0, 0]))["problems"], ["worse_than_accepted:no_incident:third/error_near_zero"])

    def test_each_limit(self):
        def lose(column, count, value):
            def change(sets):
                rows = [r for s in LIMITS["sets"] for r in sets[s].values() if r[column][1] and (r[column][0] == 0 if column == 2 else r[column][0] == r[column][1])]
                for r in rows[:count]:
                    r[column][0] = value

            return change

        def others(problems):
            return [p for p in problems if not p.startswith("worse_than_accepted:")]

        # 92 of 94 now. With 88 the lower end is 0.868, and with 91 it is 0.910.
        self.assertEqual(others(self.judged(lose(0, 1, 0))["problems"]), [])
        self.assertEqual(others(self.judged(lose(0, 4, 0))["problems"]), ["found:below_target"])
        self.assertEqual(others(self.judged(lose(1, 1, 0))["problems"]), [])
        self.assertEqual(others(self.judged(lose(1, 4, 0))["problems"]), ["reported_right:below_target"])
        self.assertEqual(others(self.judged(lose(2, 5, 1))["problems"]), ["false_alarm:above_maximum"])
        self.assertEqual(others(self.judged(lose(2, 1, 63))["problems"]), [])
        self.assertEqual(others(self.judged(lose(2, 1, 64))["problems"]), ["false_alarm_ticks"])
        for ticks, problems in ((30, []), (31, ["longest_delay"])):
            self.assertEqual(self.judged(lambda s, ticks=ticks: s["third"]["error_near_zero"].__setitem__(5, ticks))["problems"], problems)

    def test_sets_without_quiet_time_or_delays_show_nothing(self):
        def change(sets):
            for r in (r for s in LIMITS["sets"] for r in sets[s].values()):
                r[2], r[5] = [0, 0], None

        found = self.judged(change)
        self.assertEqual(found["problems"], ["false_alarm:empty_denominator", "false_alarm_ticks", "longest_delay"])
        self.assertIsNone(found["longest_delay_ticks"])

    def test_a_run_that_does_not_count(self):
        for summary, problem in (
            ({**RUN, "status": "failed"}, "benchmark_not_complete"),
            ({**RUN, "problems": ["x"]}, "benchmark_not_complete"),
            ({**RUN, "schema": "x"}, "benchmark_not_complete"),
            ({**RUN, "reports": {"expected": 10, "same": 10, "unrun": ["finality"]}}, "benchmark_not_complete"),
            ({**RUN, "seconds": 0}, "duration_not_measured"),
            ({**RUN, "seconds": 301}, "too_slow"),
        ):
            self.assertEqual(self.judged(summary=summary)["problems"], [problem])
        self.assertEqual(self.judged(summary=None)["problems"], ["benchmark_not_complete", "duration_not_measured"])
        self.assertEqual(self.judged(summary={**RUN, "seconds": 300})["problems"], [])
        self.assertEqual(self.judged(reports={**REPORTS, "third.mad": "0" * 64})["problems"], ["scores_of_another_run:third"])

    def test_scores_that_cannot_be_read(self):
        def broken(**over):
            return {**copy.deepcopy(ACCEPTED), **over}

        rows = []
        for row in (
            [[2, 1], [0, 0], [0, 1], [0, 0], 1, 1],
            [[1, 1]],
            [[1, 1], [0, 0], [0, 1], [0, 0], 1, -1],
            [[1, 1], [0, 0], [0, 1], None, 1, 1],
            [[1, 1, 1], [0, 0], [0, 1], [0, 0], 1, 1],
            [[True, 1], [0, 0], [0, 1], [0, 0], 1, 1],
            [[1, 1.5], [0, 0], [0, 1], [0, 0], 1, 1],
        ):
            bad = broken()
            bad["sets"]["dev"]["families"]["dark"] = row
            rows.append(bad)
        fewer = broken()
        del fewer["sets"]["third"]
        for bad in (*rows, fewer, broken(columns=[]), broken(schema="x")):
            with self.assertRaises(ValueError):
                judge(RUN, bad, ACCEPTED, LIMITS, REPORTS)

    def test_the_command(self):
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder) / "summary.json"
            for text, code in ((json.dumps(RUN), 0), (json.dumps({**RUN, "seconds": 999}), 1), ("{", 2)):
                place.write_text(text)
                out = io.StringIO()
                with redirect_stdout(out), redirect_stderr(io.StringIO()):
                    self.assertEqual(main([str(place)]), code)
                self.assertEqual(bool(out.getvalue()), code != 2)
