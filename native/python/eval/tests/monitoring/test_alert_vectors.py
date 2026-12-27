"""The alert, delivery and point-in-time modules on the readings of the Rust anomaly classifier.

`migration/domain/monitoring/vectors/alerts.v1.jsonl` belongs to #113, and its Rust test writes the same bytes. This is the
other half of five tests of `test/domain/anomalies/integration/neighbours.test.mjs`. The wanted values come from that file.
"""

import json
import unittest

from dsi_eval.core.canonical import sha256
from dsi_eval.core.errors import ROOT
from dsi_eval.finance.point_in_time import as_known, observation_problems
from dsi_eval.monitoring.delivery import InertSink, deliver, delivery_summary
from dsi_eval.monitoring.timeline import incidents, ledger, timeline

RAW = (ROOT / "migration/domain/monitoring/vectors/alerts.v1.jsonl").read_bytes()
LINES = [json.loads(line) for line in RAW.splitlines()]


def history(family, category):
    """The rule and the readings of one category of one family. There has to be exactly one."""
    rows = [h for x in LINES if (x["kind"], x["family"]) == ("alerts", family) for h in x["histories"] if h["rule"]["id"].endswith(f":{category}")]
    if len(rows) != 1:
        raise AssertionError(f"{len(rows)} histories for {family}, {category}")
    return rows[0]["rule"], rows[0]["readings"]


class AlertVectors(unittest.TestCase):
    def test_the_file_is_the_one_that_was_compared(self):
        self.assertEqual(sha256(RAW), "021d3cf62de6f76bc992de72185ce7798247d2e1144a86923dab57c0806c820a")
        self.assertEqual([x["kind"] for x in LINES], ["alerts"] * 3 + ["point_in_time"] * 4)

    def test_an_outage_is_one_alert_and_one_recovery_delivered_once(self):
        rule, readings = history("provider_outage", "provider_incident")
        entries, sink = ledger(rule, readings), InertSink()
        self.assertEqual([i["status"] for i in incidents(rule, readings)], ["cleared"])
        self.assertEqual([(e["entry"], e["type"]) for e in entries], [("recorded", "breached"), ("recorded", "cleared")])
        box = deliver(rule, entries, sink)
        self.assertEqual((delivery_summary(box)["complete"], sink.attempts), (True, 2))
        deliver(rule, entries, sink, outbox=box)
        self.assertEqual(sink.attempts, 2, "the same history sends nothing again")
        self.assertEqual(ledger(rule, list(reversed(readings))), entries, "the order of arrival in the file has no meaning")

    def test_a_corrected_jump_retracts_its_alert_and_says_why(self):
        rule, readings = history("corrected_jump", "legitimate_change")
        entries, sink = ledger(rule, readings), InertSink()
        self.assertEqual(incidents(rule, readings)[0]["status"], "retracted")
        self.assertIn(("retracted", "revised_reading"), [(e["entry"], e.get("cause")) for e in entries])
        deliver(rule, entries, sink)
        self.assertLessEqual({"alert", "correction"}, {n["kind"] for n in sink.received()})

    def test_a_lost_acknowledgement_stays_unresolved_and_a_real_sink_is_refused(self):
        rule, readings = history("provider_outage", "provider_incident")
        entries = ledger(rule, readings)
        self.assertEqual(delivery_summary(deliver(rule, entries, InertSink(["lost_ack"])))["unresolved"], 2)

        class Real:
            def receive(self, _key, _notice):
                return "ack"

        with self.assertRaisesRegex(TypeError, "inert"):
            deliver(rule, entries, Real())

    def test_an_abstention_neither_raises_nor_clears_an_alert(self):
        rule, readings = history("dark", "provider_incident")
        self.assertTrue(any(r["status"] == "unavailable" and r["value"] is None for r in readings))
        self.assertFalse(any(r["value"] == "1" for r in readings))
        self.assertEqual(incidents(rule, readings), [])
        dwell = {"ticks": 2, "secs": 0}
        rule |= {"grace_s": 300, "dwell": {"breach": dwell, "clear": dwell}}
        for value, state in ((None, "breached"), ("0", "cleared")):  # three real zeros do clear it, so the gaps are what keeps it
            status = "unavailable" if value is None else "observed_zero"
            ticks = [("1", "observed")] * 2 + [(value, status)] * 3
            seen = [{"at": f"2026-01-10T00:0{i}:00Z", "value": v, "status": s} for i, (v, s) in enumerate(ticks, 1)]
            self.assertEqual(timeline(rule, seen)["state"], state)

    def test_reads_at_a_past_time_return_the_wanted_observation(self):
        reads = 0
        for x in LINES[3:]:
            self.assertEqual([p for o in x["observations"] for p in observation_problems(o)], [])
            for q in x["reads"]:
                got = as_known(x["observations"], **{k: q[k] for k in ("entity", "field", "as_of", "known_by")})
                self.assertEqual(got["id"], q["want"], (x["family"], q))
                reads += 1
        self.assertEqual(reads, 32)
