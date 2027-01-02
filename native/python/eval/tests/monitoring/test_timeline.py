import os
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from dsi_eval.core.canonical import digest, sha256
from dsi_eval.core.prng import Rng
from dsi_eval.core.times import utc_ms
from dsi_eval.monitoring.delivery import InertSink, deliver, delivery_summary, notice_key
from dsi_eval.monitoring.detection import compare_detection
from dsi_eval.monitoring.timeline import incidents, known_timeline, ledger, rule_problems, stamp, timeline
from tests import legacy

START = 1772323200000  # 2026-03-01T00:00:00Z
ONE = {"ticks": 1, "secs": 0}
RULE = {
    "id": "r1",
    "tenant": "t1",
    "subject": "position-1",
    "direction": "below",
    "trigger": "1.2",
    "clear": "1.3",
    "grace_s": 900,
    "dwell": {"breach": {"ticks": 2, "secs": 0}, "clear": ONE},
}
QUICK = RULE | {"dwell": {"breach": ONE, "clear": ONE}}
FOLDER = "src/validation/monitoring/"


def at(minute):
    return stamp(START + minute * 60_000)


def o(minute, value, status="observed"):
    return {"at": at(minute), "value": value, "status": status}


def path(*values):
    return [o(m, v) for m, v in values]


def rd(minute, value, known=None, revision=0, status="observed"):
    return {"at": at(minute), "known_at": at(minute if known is None else known), "revision": revision, "value": value, "status": status}


def brief(t):
    return [f"{e['type']}@{e['at'][11:16]}" for e in t["events"]]


REVISED = [rd(0, "1.5"), rd(5, "1.1"), rd(10, "1.1"), rd(15, "1.6"), rd(5, "1.4", 60, 1)]


class Timeline(unittest.TestCase):
    def test_crossing_hysteresis_and_dwell(self):
        t = timeline(RULE, path((0, "1.5"), (5, "1.19"), (10, "1.21"), (15, "1.1"), (20, "1.1"), (25, "1.25"), (30, "1.3"), (35, "1.5")))
        self.assertEqual(brief(t), ["breached@00:20", "cleared@00:30"])
        self.assertEqual(timeline(RULE, path((0, "1.2"), (5, "1.2")))["events"], [])  # equal to the trigger is no breach
        timed = RULE | {"dwell": {"breach": {"ticks": 0, "secs": 600}, "clear": ONE}}
        self.assertEqual(brief(timeline(timed, path((0, "1"), (9, "1"), (10, "1")))), ["breached@00:10"])
        above = RULE | {"direction": "above", "clear": "1.1"}
        self.assertEqual(brief(timeline(above, path((0, "1.2"), (1, "1.3"), (2, "1.3"), (3, "1.11"), (4, "1.1")))), ["breached@00:02", "cleared@00:04"])

    def test_a_gap_is_never_a_zero_a_breach_or_a_recovery(self):
        t = timeline(RULE, [o(0, "1.1"), o(5, "1.1"), o(10, None, "unavailable"), o(20, "9", "stale"), o(25, None, "unavailable"), o(30, "1.1")])
        self.assertEqual((brief(t), t["state"]), (["breached@00:05", "coverage_lost@00:25", "coverage_restored@00:30"], "breached"))
        self.assertEqual(timeline(RULE, path((0, "NaN"), (20, "NaN")))["coverage"], "lost")
        self.assertEqual(timeline(RULE, [o(0, None, "unavailable")])["coverage"], "gap")
        self.assertEqual(timeline(RULE, path((0, 1.05), (1, True)))["gaps"], 2)  # neither is an exact value

    def test_duplicate_and_late_ticks_change_nothing(self):
        clean = timeline(RULE, path((0, "1.1"), (5, "1.1")))
        noisy = timeline(RULE, path((0, "1.1"), (0, "1.1"), (5, "1.1"), (3, "9"), (5, "9")))
        self.assertEqual((noisy["events"], noisy["ignored"]), (clean["events"], {"duplicate": 2, "out_of_order": 1}))
        self.assertEqual(timeline(RULE, path((0, "1.1"), (0, "1.1")))["events"], [])  # a repeated tick does not satisfy a dwell

    def test_unusable_rules_are_refused(self):
        self.assertEqual(rule_problems(RULE), [])
        for change in ({"trigger": 1.2}, {"clear": "1.1"}, {"direction": "sideways"}, {"grace_s": -1}, {"grace_s": True}, {"dwell": {}}, {"tenant": ""}):
            with self.assertRaises(TypeError):
                timeline(RULE | change, [])
        with self.assertRaisesRegex(TypeError, "observation time"):
            timeline(RULE, [{"at": "soon"}])


class Corrections(unittest.TestCase):
    def test_a_revision_retracts_an_incident_openly(self):
        found = incidents(RULE, REVISED)
        self.assertEqual([i["status"] for i in found], ["retracted"])
        entries = found[0]["entries"]
        self.assertEqual([f"{e['entry']}:{e['event'].split(':')[1]}" for e in entries], ["recorded:breached", "recorded:cleared", "retracted:breached", "retracted:cleared"])
        self.assertTrue(all(e["cause"] == "revised_reading" and e["known_at"] == at(60) and e["of"] for e in entries[2:]))
        self.assertEqual([incidents(RULE, REVISED[:n])[0]["status"] for n in (4, 3)], ["cleared", "open"])
        self.assertEqual(brief(known_timeline(RULE, REVISED, at(30))), ["breached@00:10", "cleared@00:15"])  # what was known then does not change

    def test_a_revision_can_reveal_a_missed_breach(self):
        entries = ledger(RULE, [rd(0, "1.1"), rd(5, "1.5"), rd(5, "1.1", 40, 1)])
        self.assertEqual([(e["entry"], e["late"], e["known_at"]) for e in entries], [("recorded", True, at(40))])
        with self.assertRaisesRegex(TypeError, "two values"):
            ledger(RULE, [rd(0, "1"), rd(0, "2")])
        with self.assertRaisesRegex(TypeError, "reading"):
            ledger(RULE, [rd(5, "1", 0)])

    def test_a_revised_start_keeps_the_incident(self):
        moved = incidents(QUICK, [rd(0, "1.5"), rd(5, "1.5"), rd(10, "1.1"), rd(15, "1.6"), rd(5, "1.1", 60, 1)])
        self.assertEqual([(i["id"], i["status"], i["opened_at"]) for i in moved], [(f"incident:r1:breached:{at(10)}", "cleared", at(5))])
        two = incidents(QUICK, [rd(0, "1.5"), rd(2, "1.5"), rd(5, "1.5"), rd(10, "1.1"), rd(2, "1.1", 12, 1), rd(15, "1.6")])
        self.assertEqual([(i["opened_at"], i["status"]) for i in two], [(at(10), "cleared"), (at(2), "cleared")])
        self.assertEqual(incidents(QUICK | {"id": "hf:cleared:x"}, [rd(0, "1.1")])[0]["status"], "open")

    def test_a_reinstated_breach_reopens_the_incident(self):
        again = [rd(0, "1.1"), rd(0, "1.5", 1, 1), rd(0, "1.1", 2, 2)]
        self.assertEqual([(i["status"], len(i["entries"])) for i in incidents(QUICK, again)], [("open", 3)])
        self.assertEqual(incidents(QUICK, [*again, rd(0, "1.5", 3, 3)])[0]["status"], "retracted")

    def test_a_late_reading_can_split_an_incident(self):
        split = incidents(QUICK, [rd(0, "1.5"), rd(5, "1.5"), rd(10, "1.1"), rd(5, "1.1", 20, 1), rd(7, "1.5", 30)])
        self.assertEqual([(i["opened_at"], i["status"]) for i in split], [(at(5), "cleared"), (at(10), "open")])
        self.assertEqual(len({i["id"] for i in split}), 2)
        for i in split:
            events = [e["event"] for e in i["entries"]]
            self.assertIn(i["opened_by"], events)
            self.assertTrue(i["cleared_by"] is None or i["cleared_by"] in events)

    def test_only_an_event_before_the_newest_reading_is_late(self):
        self.assertTrue(ledger(QUICK, [rd(0, "1.5"), rd(10, "1.5"), rd(5, "1.1", 20)])[0]["late"])
        self.assertFalse(ledger(QUICK, [rd(0, "1.1", 2)])[0]["late"])  # a delay on the way alone is not late


class Delivery(unittest.TestCase):
    ENTRIES = ledger(RULE, REVISED)
    FLIP = ledger(QUICK, [rd(0, v, i, i) for i, v in enumerate(("1.1", "1.5", "1.1", "1.5"))])

    def one(self, *script):
        sink = InertSink(script)
        return delivery_summary(deliver(RULE, self.ENTRIES[:1], sink)), sink

    def test_a_lost_acknowledgement_stays_unresolved(self):
        summary, sink = self.one("lost_ack")
        self.assertEqual(summary, {"delivered": 0, "rejected": 0, "unresolved": 1, "pending": 0, "total": 1, "complete": False})
        self.assertEqual((sink.attempts, len(sink.received())), (3, 1))
        summary, sink = self.one("lost_ack", "ack")
        self.assertEqual((summary["delivered"], len(sink.received())), (1, 1))
        self.assertEqual(self.one("drop")[0]["unresolved"], 1)
        self.assertEqual(self.one("reject")[0]["rejected"], 1)
        summary = self.one("lost_ack", "reject")[0]
        self.assertEqual((summary["unresolved"], summary["rejected"]), (1, 0))

    def test_a_correction_is_a_new_notice_and_an_overtaken_one_is_not_sent(self):
        sink = InertSink()
        deliver(RULE, self.FLIP, sink)
        self.assertEqual([n["kind"] for n in sink.received()], ["alert", "correction", "alert", "correction"])
        slow = InertSink(("drop", "drop", "drop", "ack"))
        box = deliver(RULE, self.FLIP[:2], slow)
        deliver(RULE, self.FLIP[:2], slow, outbox=box, max_attempts=6)
        self.assertEqual([n["kind"] for n in slow.received()], ["correction"])
        self.assertFalse(delivery_summary(box)["complete"])

    def test_partial_retry_cannot_send_an_alert_after_its_correction(self):
        sink = InertSink(("drop", "ack"))
        earlier, correction = self.FLIP[:2]
        box = deliver(RULE, [earlier], sink, max_attempts=1)
        deliver(RULE, [correction], sink, outbox=box)
        deliver(RULE, [earlier], sink, outbox=box)

        self.assertEqual([n["kind"] for n in sink.received()], ["correction"])
        self.assertEqual(sink.attempts, 2)
        self.assertEqual(box[notice_key(RULE, earlier)]["state"], "unresolved")

    def test_reversed_replay_sends_notices_in_knowledge_order(self):
        sink = InertSink()
        entries = self.FLIP[::-1]
        box = deliver(RULE, entries, sink)
        deliver(RULE, entries, sink, outbox=box)

        self.assertEqual([n["key"] for n in sink.received()], [notice_key(RULE, entry) for entry in self.FLIP])
        self.assertEqual(sink.attempts, len(self.FLIP))

    def test_overtaking_is_scoped_to_the_same_event_and_rule(self):
        sink = InertSink(("drop", "ack"))
        earlier, correction = self.FLIP[:2]
        box = deliver(RULE, [earlier], sink, max_attempts=1)
        deliver(RULE | {"subject": "position-2"}, [correction], sink, outbox=box)
        deliver(RULE | {"tenant": "t2"}, [correction], sink, outbox=box)
        deliver(RULE | {"id": "r2"}, [correction], sink, outbox=box)
        deliver(RULE, [correction | {"event": "another-event"}], sink, outbox=box)
        deliver(RULE, [earlier], sink, outbox=box)

        self.assertEqual(box[notice_key(RULE, earlier)]["state"], "delivered")

    def test_nothing_is_received_twice(self):
        sink = InertSink()
        box = deliver(RULE, self.ENTRIES, sink)
        deliver(RULE, [*self.ENTRIES, *self.ENTRIES], sink, outbox=box)
        self.assertEqual(len(sink.received()), len(self.ENTRIES))
        self.assertEqual(sum(n["kind"] == "correction" for n in sink.received()), 2)
        self.assertNotEqual(notice_key(RULE, self.ENTRIES[0]), notice_key(RULE | {"tenant": "t2"}, self.ENTRIES[0]))

    def test_only_an_inert_sink_is_allowed(self):
        class Live(InertSink):
            def receive(self, key, notice):
                raise AssertionError("it was sent")

        for sink in (Live(), object()):
            with self.assertRaisesRegex(TypeError, "inert"):
                deliver(RULE, self.ENTRIES, sink)
        with self.assertRaises(AttributeError):
            InertSink().receive = print


class Detection(unittest.TestCase):
    def test_lead_time_misses_and_a_flap(self):
        now = QUICK | {"clear": "1.2"}
        full = [o(i, "1.1" if 31 <= i < 40 or 95 <= i < 170 else "1.5") for i in range(181)]
        r = compare_detection(now, full, {"shared": [at(m) for m in (0, 31, 40, 95, 170)], "scheduled": [at(m) for m in (0, 60, 120, 180)]})
        shared, scheduled = r["arms"]["shared"], r["arms"]["scheduled"]
        self.assertEqual((r["incidents"], shared["missed"], shared["max_delay_s"], scheduled["missed"], scheduled["delay_s"]), (2, 0, 0, 1, [None, 1500]))
        self.assertEqual(r["lead_s"], {"of": "shared", "over": "scheduled", "per_incident": [None, 1500]})
        # With hysteresis, a reader who skips the recovery between two breaches still holds the first alert.
        flap = path((0, "1.5"), (1, "1.1"), (2, "1.15"), (3, "1.5"), (4, "1.1"), (5, "1.1"), (6, "1.5"))
        self.assertEqual(compare_detection(RULE, flap, {"a": [x["at"] for x in flap]})["arms"]["a"]["missed"], 0)
        with self.assertRaisesRegex(TypeError, "reading time in a"):
            compare_detection(RULE, flap, {"a": ["soon"]})
        with self.assertRaisesRegex(TypeError, "not in order"):
            compare_detection(RULE, flap, {"a": [at(3), at(1)]})

    def test_false_alerts_and_duplicates(self):
        slow = QUICK | {"clear": "1.2", "dwell": {"breach": {"ticks": 2, "secs": 0}, "clear": ONE}}
        dips = path((0, "1.5"), (10, "1.1"), (11, "1.5"), (20, "1.1"), (21, "1.5"))
        f = compare_detection(slow, dips, {"sparse": [at(0), at(10), at(20)]})["arms"]["sparse"]
        self.assertEqual((f["incidents"], f["alerts"], f["false_alerts"]), (0, 1, 1))
        held = QUICK | {"clear": "1.2", "dwell": {"breach": ONE, "clear": {"ticks": 2, "secs": 0}}}
        steps = path((0, "1.1"), (1, "1.5"), (2, "1.1"), (3, "1.5"), (4, "1.1"))
        g = compare_detection(held, steps, {"steady": [at(m) for m in range(5)], "odd": [at(m) for m in (0, 1, 3, 4)]})["arms"]
        self.assertEqual((g["steady"]["duplicates"], g["odd"]["duplicates"]), (0, 1))

    def test_the_median_of_an_even_number_is_the_mean(self):
        full = [o(i, "1.1" if 10 <= i < 40 or 50 <= i < 90 else "1.5") for i in range(101)]
        self.assertEqual(compare_detection(QUICK, full, {"a": [at(m) for m in (0, 10, 45, 70, 95)]})["arms"]["a"]["median_delay_s"], 600)


def random_rule(g):
    def dwell():
        return {"ticks": g.int(0, 3), "secs": g.pick([0, 0, 300, 900])}

    below = g.int(0, 1) == 1
    levels = {"direction": "below" if below else "above", "trigger": "1.25", "clear": g.pick(["1.25", "1.5"] if below else ["1.25", "1"])}
    return RULE | levels | {"grace_s": g.pick([0, 600, 900]), "dwell": {"breach": dwell(), "clear": dwell()}}


def random_path(g, longest=40):
    minute, out = 0, []
    for _ in range(g.int(1, longest)):
        minute = max(0, minute + g.pick([-3, 0, 1, 5, 5, 5, 12]))
        status = g.pick(["observed"] * 4 + ["partial", "observed_zero", "stale", "unavailable"])
        out.append(o(minute, g.pick(["0.75", "1", "1.125", "1.25", "1.375", "1.5", "7/4", 1]) if g.int(0, 12) else None, status))
    return out


def random_readings(g):
    """Readings with late arrivals and revisions."""
    out = {}
    for _ in range(g.int(3, 14)):
        minute, revision = g.int(0, 8) * 5, g.int(0, 2)
        out[minute, revision] = rd(minute, g.pick(["1", "1.1", "1.25", "1.5", None]), minute + revision * 7 + g.int(0, 2) * 5, revision, g.pick(["observed"] * 5 + ["stale"]))
    return list(out.values())


@unittest.skipUnless(legacy.available(), "the JavaScript reference is not installed")
class AgainstTheOldCode(unittest.TestCase):
    def same(self, calls, mine):
        got = legacy.call(calls)
        self.assertEqual([r.get("error") for r in got if "error" in r], [])
        for call, old, new in zip(calls, got, mine, strict=True):
            self.assertEqual(digest(old["ok"]), digest(new), call["args"])

    def test_timelines(self):
        g = Rng("timelines")
        cases = [(random_rule(g), random_path(g)) for _ in range(1500)]
        mine = [timeline(*c) for c in cases]
        self.assertGreater(sum(len(t["events"]) for t in mine), 1500)
        self.same([{"module": FOLDER + "timeline.mjs", "export": "timeline", "args": list(c)} for c in cases], mine)

    def test_ledgers_and_incidents(self):
        g = Rng("ledgers")
        cases = [(random_rule(g) if g.int(0, 1) else QUICK, random_readings(g)) for _ in range(1500)]
        for name, port in (("ledger", ledger), ("incidents", incidents)):
            mine = [port(*c) for c in cases]
            self.assertGreater(sum(map(len, mine)), 1000)
            self.same([{"module": FOLDER + "timeline.mjs", "export": name, "args": list(c)} for c in cases], mine)

    def test_detection(self):
        g, cases = Rng("detection"), []
        for _ in range(400):
            full = [o(m, g.pick(["1.1", "1.1", "1.25", "1.5"])) for m in range(0, 60, g.pick([1, 5]))]
            arms = {a: [at(m) for m in range(g.int(0, 5), 50, g.int(3, 17))] for a in ("a", "b", "c")[: g.int(1, 3)]}
            cases.append((random_rule(g), full, arms))
        self.same([{"module": FOLDER + "detection.mjs", "export": "compareDetection", "args": list(c)} for c in cases], [compare_detection(*c) for c in cases])

    def test_notice_keys(self):
        entries = [*Delivery.ENTRIES, *Delivery.FLIP]
        self.same([{"module": FOLDER + "delivery.mjs", "export": "noticeKey", "args": [RULE, e]} for e in entries], [notice_key(RULE, e) for e in entries])


CLONE = os.environ.get("DSI_WEBSITE_REPO")
BLOB = "ecafce5bd6b2eb8812e8250eff9fd203f48cb93f"  # worker/lib/alert-state.js in compat/website.lock.json


class PinnedProduct(unittest.TestCase):
    @unittest.skipUnless(CLONE and legacy.available(), "set DSI_WEBSITE_REPO to run")
    def test_the_product_state_machine_gives_the_same_events(self):
        source = subprocess.run(["git", "-C", CLONE, "cat-file", "blob", BLOB], capture_output=True, check=True).stdout
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        file = folder / "alert-state.mjs"
        file.write_bytes(source)
        self.assertEqual(sha256(source), "b786cf6d24023c77b72292230c3bc8c1b955c0c66b549f506be633f3cae3bdcc")

        def number(v):
            return None if v is None else float(Fraction(v))  # every value here is a small dyadic fraction

        def rule_of(r):
            dwell = {f"{to}_{k}": r["dwell"][own][k] for own, to in (("breach", "trigger"), ("clear", "clear")) for k in ("ticks", "secs")}
            params = {"direction": r["direction"], "trigger": number(r["trigger"]), "clear": number(r["clear"]), "coverage_grace_secs": r["grace_s"], "dwell": dwell}
            return {"id": "r1", "kind": "metric", "params": params}

        g = Rng("alert-upstream")
        cases = [(random_rule(g), random_path(g)) for _ in range(4000)]
        got = legacy.call([{"module": str(file), "export": "replay", "args": [rule_of(r), [x | {"value": number(x["value"])} for x in seen]]} for r, seen in cases], timeout=300)
        events = 0
        for (rule, seen), answer in zip(cases, got, strict=True):
            up, mine = answer["ok"], timeline(rule, seen)
            events += len(mine["events"])
            self.assertEqual([(e["type"], utc_ms(e["at"])) for e in mine["events"]], [(e["type"], e["at"]) for e in up["events"]], (rule, seen))
            self.assertEqual((mine["state"], mine["coverage"], mine["ignored"]["duplicate"]), (up["memory"]["state"], up["memory"]["coverage"], up["outcomes"].count("duplicate")))
        self.assertGreater(events, 4000)
