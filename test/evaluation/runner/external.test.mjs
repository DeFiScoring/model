import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { recordProblem } from "../../../src/domain/anomalies/observation.mjs";
import { CASES, FAMILIES, build, scoreTape, setDigest, summarize } from "../../../evaluation/runner/external/anomalies-fifth.mjs";
import * as sixth from "../../../evaluation/runner/external/anomalies-sixth.mjs";
import * as seventh from "../../../evaluation/runner/external/anomalies-seventh.mjs";

test("the fifth anomaly set is frozen, valid and consistent", () => {
  assert.equal(CASES.length, 90); assert.equal(setDigest(), "42216dc07bb1051664458bdb2cfbf6e34817bf034235c557467436477449dfda");
  for (const c of CASES.filter((x) => x.seed === 71)) { const x = build(c), last = Date.parse(x.end); assert.ok(x.records.every((r) => recordProblem(r) === null), c.family); assert.equal(new Set(x.records.map((r) => r.id)).size, x.records.length); assert.ok(x.labels.every((l) => l.from >= x.start && Date.parse(l.to) <= last && l.from < l.to)); assert.equal(x.labels.length === 0, c.family.startsWith("quiet_")); }
});
test("a replaced block never comes back under its old hash", () => {
  for (const family of ["five_blocks_replaced", "quiet_deep_readings"]) { const x = build({ family, seed: 71 }), reorg = x.records.find((r) => r.event === "reorg"), gone = new Set(reorg.orphaned), used = (when) => x.records.some((r) => r.type === "observation" && when(r) && gone.has(r.block.hash)); assert.equal(used((r) => r.collected_at > reorg.first_known_at), false); assert.equal(used(() => true), family === "five_blocks_replaced"); }
});
test("the scorer rewards the right verdict only", () => {
  const x = build({ family: "crash", seed: 71 }), all = (f) => { const out = []; for (const s of ["market.one", "market.two"]) for (let t = Date.parse(x.start) + 60_000; t <= Date.parse(x.end); t += 60_000) out.push({ subject: `net.synthetic|${s}|metric.level`, at: new Date(t).toISOString().replace(".000Z", "Z"), category: f(t) }); return out; }, [a, b] = [Date.parse(x.labels[0].from), Date.parse(x.labels[0].to)], inside = (t) => t > a && t <= b;
  const right = scoreTape(x, all((t) => (inside(t) ? "legitimate_change" : "none"))); assert.deepEqual([right.labels.map((l) => [l.found, l.latency, l.ticks, l.right, l.wrong]), right.alarms, right.abstained, right.unheard], [[[true, 0, 3, 3, 0], [true, 0, 3, 3, 0]], 0, 0, 0]);
  const wrong = scoreTape(x, all((t) => (inside(t) ? "provider_incident" : "chain_incident"))); assert.ok(wrong.labels.every((l) => !l.found && l.wrong === 3) && wrong.alarms === wrong.quiet && wrong.quiet > 100);
  const shy = scoreTape(x, all(() => "unknown")); assert.ok(shy.labels.every((l) => l.abstained === 3) && shy.alarms === 0 && shy.abstained === shy.quiet); const silent = scoreTape(x, []); assert.ok(silent.unheard === silent.quiet && silent.labels.every((l) => l.missed === 3));
  assert.equal(scoreTape(x, [...all(() => "none"), ...all(() => "unknown")]).abstained, 0, "a later restatement does not replace the first verdict");
  const s = summarize([{ family: "crash", score: right }, { family: "quiet_plain", score: { ...silent, labels: [] } }]); assert.deepEqual([s.incident_families_all_found.k, s.quiet_ticks.unheard], [1, silent.quiet]); assert.equal(s.by_family.length, Object.keys(FAMILIES).length);
});
test("the recorded first score belongs to the frozen set", () => {
  const r = JSON.parse(readFileSync(new URL("../../../evaluation/runner/external/anomalies-fifth.first-score.v1.json", import.meta.url), "utf8")); for (const s of r.scores) { assert.equal(s.set_digest, setDigest()); assert.match(s.subject_commit, /^[0-9a-f]{40}$/); assert.deepEqual([s.incident_families_all_found.k, s.incident_families_all_found.n], [19, 20]); }
});
test("the sixth set is frozen, valid, and its scorer rewards the right verdict only", () => {
  const S = sixth; assert.equal(S.CASES.length, 78); assert.equal(S.setDigest(), "195d58a8bca45c4259be71c58576a07348de2be54f906ada2cbd1011a4343f84");
  for (const c of S.CASES.filter((x) => x.seed === 81)) {
    const x = S.build(c), at = (l, t) => t > Date.parse(l.from) && t <= Date.parse(l.to), all = (f) => { const out = []; for (const m of ["market.one", "market.two"]) { const subject = `net.synthetic|${m}|metric.level`; for (let t = Date.parse(x.start) + 60_000; t <= Date.parse(x.end); t += 60_000) out.push({ subject, at: new Date(t).toISOString(), category: f(x.labels.find((l) => l.subject === subject && at(l, t))) }); } return out; };
    assert.ok(x.records.every((r) => recordProblem(r) === null), c.family); assert.equal(new Set(x.records.map((r) => r.id)).size, x.records.length);
    const right = S.scoreTape(x, all((l) => l?.accept[0] ?? "none")), wrong = S.scoreTape(x, all((l) => (l ? "model_revision" : "chain_incident")));
    assert.ok(right.labels.every((l) => l.found && l.right === l.ticks) && right.alarms === 0, c.family); assert.ok(wrong.labels.every((l) => !l.found && l.right === 0) && wrong.alarms === wrong.quiet, c.family);
  }
  const r = JSON.parse(readFileSync(new URL("../../../evaluation/runner/external/anomalies-sixth.first-score.v1.json", import.meta.url), "utf8"));
  assert.deepEqual(r.scores.map((s) => [s.set_digest === S.setDigest(), s.incident_families_all_found.k, s.quiet_ticks.alarms]), [[true, 13, 114], [true, 13, 10]]);
});
test("the seventh set is frozen, valid, and its scorer rewards the right verdict only", () => {
  const S = seventh; assert.equal(S.CASES.length, 54); assert.equal(S.setDigest(), "f38dacd60d8fe1d53739d55ff8ad1a4f98d813fe2c76836bda3b4846c3e32b19");
  for (const c of S.CASES.filter((x) => x.seed === 91)) {
    const x = S.build(c), at = (l, t) => t > Date.parse(l.from) && t <= Date.parse(l.to), all = (f) => { const out = []; for (const m of ["market.one", "market.two"]) { const subject = `net.synthetic|${m}|metric.level`; for (let t = Date.parse(x.start) + 60_000; t <= Date.parse(x.end); t += 60_000) out.push({ subject, at: new Date(t).toISOString(), category: f(x.labels.find((l) => l.subject === subject && at(l, t))) }); } return out; };
    assert.ok(x.records.every((r) => recordProblem(r) === null), c.family); assert.equal(new Set(x.records.map((r) => r.id)).size, x.records.length);
    const right = S.scoreTape(x, all((l) => l?.accept[0] ?? "none")), wrong = S.scoreTape(x, all((l) => (l ? "model_revision" : "chain_incident")));
    assert.ok(right.labels.every((l) => l.found && l.right === l.ticks) && right.alarms === 0, c.family); assert.ok(wrong.labels.every((l) => !l.found && l.right === 0) && wrong.alarms === wrong.quiet, c.family);
  }
  const r = JSON.parse(readFileSync(new URL("../../../evaluation/runner/external/anomalies-seventh.first-score.v1.json", import.meta.url), "utf8"));
  assert.deepEqual(r.scores.map((s) => [s.set_digest === S.setDigest(), s.incident_families_all_found.k, s.quiet_ticks.alarms]), [[true, 6, 46], [true, 6, 40], [true, 9, 0]]);
});
