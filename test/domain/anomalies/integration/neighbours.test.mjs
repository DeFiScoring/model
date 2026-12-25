// Runs the adapters against the real neighbouring modules. Those are in
// separate pull requests (#42 and #52). Where one is absent the test is
// skipped and says so: that is an open integration requirement, not a pass.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { alertReadings, chainRecords, simulateAlerts, toEvidence, toLedgerItem, toValidationObservation } from "../../../../src/domain/anomalies/adapters.mjs";
import { iso, subjectKey, time } from "../../../../src/domain/anomalies/observation.mjs";
import { atTick, dev, live, run, SUBJECT } from "../support.mjs";

const load = async (path) => { const url = new URL(`../../../../src/${path}`, import.meta.url); return existsSync(fileURLToPath(url)) ? import(url) : null; };
const [timeline, delivery, pit, ledger, chains] = await Promise.all(["validation/monitoring/timeline.mjs", "validation/monitoring/delivery.mjs", "validation/point-in-time.mjs", "domain/replay/ledger.mjs", "domain/chains/replay.mjs"].map(load));
const needs = (mods, pr) => ({ skip: mods.every(Boolean) ? false : `needs the modules of pull request ${pr}` });
const port = timeline && { ...timeline, ...delivery };
const alerts = (x, sink) => simulateAlerts(port, run(x).events.filter((e) => e.subject === SUBJECT), { sink });

test("an outage is one alert and one recovery, delivered once to an inert sink", needs([timeline, delivery], 42), () => {
  const x = dev("provider_outage"), sink = delivery.inertSink(), [a, ...more] = alerts(x, sink);
  assert.equal(more.length, 0); assert.equal(a.rule.id, `anomaly:${SUBJECT}:provider_incident`);
  assert.deepEqual(a.incidents.map((i) => i.status), ["cleared"]);
  assert.deepEqual(a.entries.map((e) => [e.entry, e.type]), [["recorded", "breached"], ["recorded", "cleared"]]);
  assert.equal(delivery.deliverySummary(a.outbox).complete, true); assert.equal(sink.attempts(), 2);
  delivery.deliver(a.rule, a.entries, sink, { outbox: a.outbox });
  assert.equal(sink.attempts(), 2, "the same history sends nothing again");
  assert.deepEqual(alerts(x, delivery.inertSink())[0].entries, a.entries, "a replayed history gives the same alerts");
});
test("a corrected jump retracts its alert and says why", needs([timeline, delivery], 42), () => {
  const sink = delivery.inertSink(), a = alerts(dev("corrected_jump"), sink).find((y) => y.rule.id.endsWith("legitimate_change"));
  assert.equal(a.incidents[0].status, "retracted");
  assert.ok(a.entries.some((e) => e.entry === "retracted" && e.cause === "revised_reading"));
  assert.ok(sink.received().some((n) => n.kind === "alert") && sink.received().some((n) => n.kind === "correction"));
});
test("a lost acknowledgement stays unresolved, and a real sink is refused", needs([timeline, delivery], 42), () => {
  const [a] = alerts(dev("provider_outage"), delivery.inertSink(["lost_ack"]));
  assert.equal(delivery.deliverySummary(a.outbox).unresolved, 2);
  assert.throws(() => alerts(dev("provider_outage"), { receive: () => "ack" }), /inert/);
});
test("an abstention neither raises nor clears an alert", needs([timeline], 42), () => {
  const events = run(dev("dark")).events, readings = alertReadings(events, { subject: SUBJECT, category: "provider_incident" });
  assert.ok(readings.some((r) => r.status === "unavailable" && r.value === null) && !readings.some((r) => r.value === "1"));
  const at = (i, value) => ({ at: atTick(i), known_at: atTick(i), revision: 0, value, status: value === null ? "unavailable" : value === "1" ? "observed" : "observed_zero" });
  const t = timeline.timeline({ ...simulateRule(), grace_s: 300 }, [at(1, "1"), at(2, "1"), at(3, null), at(4, null), at(5, null)]);
  assert.equal(t.state, "breached");
});
const simulateRule = () => ({ id: "r", tenant: "synthetic", subject: SUBJECT, direction: "above", trigger: "0.5", clear: "0.5", dwell: { breach: { ticks: 2, secs: 0 }, clear: { ticks: 2, secs: 0 } } });

test("reads at a past time agree with the validation module", needs([pit], 42), () => {
  for (const family of ["corrected_jump", "late_correction", "delayed_indexing", "reorganization"]) {
    const x = dev(family), obs = x.records.map((r) => (r.type === "observation" ? toValidationObservation(r) : null)).filter(Boolean);
    for (const i of [10, 30, 36, 44]) for (const provider of ["feed.b", "feed.c"]) {
      const T = time(atTick(i)), mine = x.records.filter((r) => r.subject === "market.one" && r.provider === provider && r.value !== null && time(r.first_known_at) <= T).sort((a, b) => time(b.effective_at) - time(a.effective_at) || b.revision - a.revision)[0];
      const theirs = pit.asKnown(obs, { entity: `${SUBJECT}|${provider}`, field: "metric.level", as_of: iso(T), known_by: iso(T) });
      assert.equal(theirs.id, mine.id, `${family} ${provider} ${i}`);
    }
  }
});
test("the ingestion ledger accepts the same records and reads the same values", needs([ledger], 52), () => {
  const x = dev("late_correction"), L = ledger.createLedger({ maxAgeSeconds: 3_600, allowedLicences: ["synthetic"] });
  const rows = live(x).filter((r) => r.type === "observation" && r.subject === "market.one" && time(r.first_known_at) <= time(atTick(45)));
  rows.forEach((r, i) => assert.equal(L.deliver({ attempt_id: `a${i}`, known_at: r.first_known_at, items: [toLedgerItem(r, { licence: "synthetic", owner: "synthetic" })] }).result, "applied"));
  for (const i of [12, 30, 40]) for (const provider of ["feed.b", "feed.c"]) {
    const got = L.read({ source_id: provider, partition: x.network, subject_id: "market.one", asOf: atTick(i) }), want = rows.filter((r) => r.provider === provider && time(r.first_known_at) <= time(atTick(i))).sort((a, b) => time(b.effective_at) - time(a.effective_at) || b.revision - a.revision)[0];
    assert.equal(got.value, want.value);
  }
  const pair = (names) => ledger.corroborate(names.map((p) => ({ source_id: p, status: "observed", value: "1", upstream_group: x.records.find((r) => r.provider === p).upstream })), { tolerance: "0" }).status;
  assert.equal(pair(["feed.a", "feed.d"]), "single_source"); assert.equal(pair(["feed.a", "feed.b"]), "corroborated");
});
test("a reorganization found by the canonical replay explains the orphaned readings", needs([chains], 52), () => {
  const x = dev("unconfirmed_reorganization"), report = x.records.find((r) => r.event === "reorg"), n0 = report.ancestor, start = { position: n0, hash: "0x00000000" };
  const replay = chains.createReplay({ network: "eip155:1", start, maxRewind: 64 }), branch = (hashes) => hashes.reduce((parent, hash, i) => { replay.apply({ network: "eip155:1", op: "header", position: n0 + 1 + i, hash, parent }); replay.apply({ network: "eip155:1", op: "logs", block_hash: hash, total: 0, items: [] }); return hash; }, start.hash);
  replay.apply({ network: "eip155:1", op: "head", hash: branch(report.orphaned), seq: 1 });
  const fresh = report.orphaned.map((_, i) => (i === report.orphaned.length - 1 ? report.block.hash : `0x0000000${i}aa`));
  replay.apply({ network: "eip155:1", op: "head", hash: branch(fresh), seq: 2 });
  const found = chainRecords(replay, { network: x.network, source: "replay.local", upstream: null, known_at: () => report.first_known_at, block: (hash) => ({ ...report.block, hash }) });
  assert.equal(found.length, 1); assert.deepEqual(found[0].orphaned, report.orphaned);
  const causes = run({ ...x, records: [...x.records.filter((r) => r !== report), ...found] }).verdicts.filter((v) => v.subject === SUBJECT).map((v) => v.cause);
  assert.ok(causes.includes("reorganization") && !causes.includes("unconfirmed_reorganization"));
});
test("verdicts become candidate evidence that passes the shared contract", () => {
  const v = run(dev("market_jump")).verdicts.find((y) => y.category === "legitimate_change"), e = toEvidence(v);
  assert.deepEqual([e.admission, e.trust, e.content_digest], ["candidate", "deterministic", v.digest]); assert.ok(e.parents.length);
  assert.throws(() => alertReadings([], { subject: SUBJECT, category: "unknown" }), (err) => err.code === "category_cannot_alert");
  assert.equal(subjectKey(live(dev("quiet")).find((r) => r.type === "observation")).split("|").length, 3);
});
