// The conversions themselves, without the neighbouring modules.
// integration/neighbours.test.mjs runs them against the real ones.
import test from "node:test";
import assert from "node:assert/strict";
import { alertReadings, simulateAlerts, toLedgerItem, toValidationObservation } from "../../../src/domain/anomalies/adapters.mjs";
import { recordDigest } from "../../../src/domain/anomalies/observation.mjs";
import { atTick, dev, live, SUBJECT } from "./support.mjs";

const o = live(dev("quiet")).find((r) => r.type === "observation" && r.subject === "market.one" && r.provider === "feed.b");
const verdict = (i, category, more = {}) => ({ kind: "verdict", subject: SUBJECT, at: atTick(i), known_by: atTick(i), category, findings: [], ...more });

test("alert readings: held, further finding, gap, clear and a later revision", () => {
  const events = [verdict(1, "provider_incident"), verdict(2, "chain_incident", { findings: [{ category: "provider_incident" }] }), verdict(3, "unknown"), verdict(4, "unknown", { findings: [{ category: "provider_incident" }] }), verdict(5, "none"), { ...verdict(5, "none"), subject: "other|x|y" },
    { kind: "restatement", subject: SUBJECT, at: atTick(1), known_by: "2026-01-10T00:06:00.400Z", after: { category: "none", findings: [] } }, { kind: "restatement", subject: SUBJECT, at: atTick(1), known_by: atTick(8), after: { category: "provider_incident", findings: [] } }, { kind: "restatement", subject: SUBJECT, at: atTick(2), known_by: atTick(8), after: null }];
  const rows = alertReadings(events, { subject: SUBJECT, category: "provider_incident" });
  assert.deepEqual(rows.map((r) => [r.value, r.status, r.revision]), [["1", "observed", 0], ["1", "observed", 0], [null, "unavailable", 0], ["1", "observed", 0], ["0", "observed_zero", 0], ["0", "observed_zero", 1], ["1", "observed", 2]]);
  assert.equal(rows[5].known_at, "2026-01-10T00:06:01Z", "a part of a second is rounded up, never down");
  for (const category of ["none", "unknown", "insufficient_evidence", "invented"]) assert.throws(() => alertReadings(events, { subject: SUBJECT, category }), (e) => e.code === "category_cannot_alert");
});
test("simulated alerts: one history for each subject and category that ever held", () => {
  const calls = [], port = { ledger: (rule, rows) => { calls.push([rule.id, rows.length]); return ["entry"]; }, incidents: () => ["incident"], deliver: (rule, entries, sink) => [rule.id, entries, sink] };
  const out = simulateAlerts(port, [verdict(1, "provider_incident"), verdict(2, "unknown"), { ...verdict(1, "chain_incident"), subject: "a|b|c" }], { sink: "inert" });
  assert.deepEqual(calls, [["anomaly:a|b|c:chain_incident", 1], [`anomaly:${SUBJECT}:provider_incident`, 2]]);
  assert.deepEqual(out[1].outbox, [`anomaly:${SUBJECT}:provider_incident`, ["entry"], "inert"]); assert.deepEqual(out[1].incidents, ["incident"]);
});
test("a reading for the validation module, or null when it cannot be one", () => {
  const got = toValidationObservation(o);
  assert.deepEqual([got.id, got.entity, got.value, got.source, got.revision], [o.id, `${SUBJECT}|feed.b`, o.value, "feed.b", 0]); assert.ok(got.known_at >= o.first_known_at);
  const bad = [{ status: "unavailable", value: null, missing_reason: "reason.x" }, { effective_at: "2026-01-10T00:01:00.500Z", collected_at: "2026-01-10T00:02:00.000Z", first_known_at: "2026-01-10T00:02:00.000Z" }, { effective_at: "2026-02-01T00:00:00.000Z" }];
  for (const x of bad) assert.equal(toValidationObservation({ ...o, ...x }), null, JSON.stringify(x));
  assert.notEqual(toValidationObservation({ ...o, effective_at: o.first_known_at.replace(/\.\d+Z/, ".000Z"), first_known_at: o.first_known_at.replace(/\.\d+Z/, ".000Z"), collected_at: o.first_known_at.replace(/\.\d+Z/, ".000Z") }), null, "known at once is possible");
  assert.equal(toValidationObservation(dev("quiet").records.find((r) => r.type === "chain")), null);
});
test("an item for the ingestion ledger", () => {
  const terms = { licence: "synthetic", owner: "synthetic" }, item = toLedgerItem(o, terms);
  assert.deepEqual([item.source_revision, item.reason, item.status, item.value], [1, null, "observed", o.value]); assert.equal(item.raw_digest, recordDigest(o)); assert.deepEqual(item.chain_ref, { network: o.network, position: o.block.number, hash: o.block.hash });
  assert.equal(toLedgerItem({ ...o, block: null }, terms).chain_ref, null);
  const empty = (status, missing_reason) => { const x = toLedgerItem({ ...o, status, value: null, missing_reason }, terms); return [x.status, x.reason]; };
  assert.deepEqual(empty("no_activity", "reason.quiet"), ["missing", "no_activity"]); assert.deepEqual(empty("unavailable", "reason.down"), ["unavailable", "reason.down"]);
  assert.throws(() => toLedgerItem(dev("quiet").records.find((r) => r.type === "chain"), terms), (e) => e.code === "not_an_observation");
});
