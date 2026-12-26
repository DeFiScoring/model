// When a final block that does not move is an incident. See finality/families.mjs.
import test from "node:test";
import assert from "node:assert/strict";
import { finalityRhythm } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { runScenario, score } from "../../../src/domain/anomalies/evaluate.mjs";
import { LIMITS } from "../../../src/domain/anomalies/state.mjs";
import { CHAIN_SLOWS, KINDS, MARKS_MISSING, RHYTHMS, UPSTREAMS_MERGE, finalityScenario } from "./finality/families.mjs";

const config = configure(), MIN = 60_000;
/** One node, asked every minute. `moves` lists the minutes at which the final block goes up by `size`; the head grows by `pace` a minute. */
const marks = (moves, { minutes = 100, size = 10, pace = 10, lag = 20 } = {}) => { let n = 1_000, rows = []; for (let i = 0; i < minutes; i++) { if (moves.includes(i)) n += size; rows.push({ t: i * MIN, number: n }); } return [{ x: rows }, (t) => 1_000 + lag + (t / MIN) * pace]; };
const every = (k, n = 100) => Array.from({ length: n }, (_, i) => i).filter((i) => i && i % k === 0);
const rhythm = (moves, o) => finalityRhythm(...marks(moves, o), config);

test("the limit counts missing updates of the chain itself, and never less than the stall floor", () => {
  const slow = rhythm(every(10)); assert.equal(slow.step_ms, 10 * MIN); assert.equal(slow.wait_ms, 30 * MIN); assert.equal(slow.updates, 9); assert.equal(slow.sure, true);
  const quick = rhythm(every(1), { pace: 10 }); assert.equal(quick.wait_ms, 4 * MIN, "one minute, and the floor of three"); assert.equal(quick.lag, 20 + 20, "usual distance and two updates of ten blocks");
  assert.equal(rhythm(every(10), { size: 4_000, pace: 400, lag: 9_000 }).wait_ms, slow.wait_ms, "the same rhythm on a chain with forty times as many blocks");
});
test("few updates support an abstention, fewer support nothing", () => {
  assert.equal(rhythm(every(12, 97)).updates, 8); assert.equal(rhythm(every(12, 97)).sure, true); assert.equal(rhythm(every(12, 96)).sure, false); assert.equal(rhythm([20, 40, 60]).sure, false); assert.equal(rhythm([20, 40]), null); assert.equal(rhythm([]), null); assert.equal(finalityRhythm({}, () => 1, config), null);
  assert.equal(finalityRhythm(marks(every(10))[0], () => null, config), null, "without a head nobody can say how far behind it is");
});
test("one long wait in the calibration window does not teach the classifier to accept stalls, three do", () => {
  const holes = (...from) => every(2).filter((i) => !from.some((f) => i > f && i < f + 20)), usual = rhythm(every(2)).wait_ms;
  assert.equal(rhythm(holes(10)).wait_ms, usual); assert.equal(rhythm(holes(10, 40, 70)).wait_ms, 30 * MIN, "half as much again as the longest");
});
test("two nodes count as one chain: the number of updates is not a sum", () => { const [{ x }, head] = marks(every(20)); assert.equal(finalityRhythm({ x, y: x }, head, config).updates, 4); });

const result = (rhythm, kind, over) => { const x = finalityScenario({ rhythm, kind, seed: "test-1" }), r = runScenario(x, over); return { ...score(x, r), causes: new Set(r.events.filter((e) => e.kind === "verdict" && e.category !== "none").map((e) => `${e.category}/${e.cause}`)) }; };
for (const name of Object.keys(RHYTHMS)) test(`${name}: a stall is found or withheld, and ordinary gaps are quiet`, () => {
  const stall = result(name, "stall"), [l] = stall.labels;
  if (name === "few_updates") { assert.equal(l.detected, false); assert.ok(l.abstained > 0); assert.deepEqual([...stall.causes], ["insufficient_evidence/finality_rhythm_not_established"]); }
  else { assert.ok(l.detected); assert.deepEqual([...stall.causes], ["chain_incident/finality_stall"]); assert.ok(l.latency_ticks <= Math.max(4, Math.ceil(3 * RHYTHMS[name].step / MIN)) + 2, `${l.latency_ticks}`); }
  if (name === "irregular_votes") return; // the next test
  for (const kind of ["quiet", "one_update_missing", "two_updates_missing", "one_node_stuck"]) { const r = result(name, kind); assert.ok(r.quiet.alarmed <= (kind === "two_updates_missing" && RHYTHMS[name].late ? 2 : 0), `${kind} ${r.quiet.alarmed}`); assert.equal(r.quiet.abstained, 0); }
});
test("irregular updates: a long ordinary wait still raises a rare false alarm, which is a known limit", () => {
  let alarmed = 0, ticks = 0; for (let i = 0; i < 12; i++) { const x = finalityScenario({ rhythm: "irregular_votes", kind: "quiet", seed: `limit-${i}` }), q = score(x, runScenario(x)).quiet; alarmed += q.alarmed; ticks += q.ticks; } assert.ok(alarmed / ticks < 0.01, `${alarmed}/${ticks}`);
});
test("a wait a little above the usual limit is the tail of the rhythm and raises the limit", () => {
  const steady = every(1).filter((i) => ![50, 51, 52, 53].includes(i)); assert.equal(rhythm(steady).wait_ms, 6 * MIN, "five minutes were seen, and one update more is allowed"); assert.equal(rhythm(every(1).filter((i) => i < 50 || i > 55)).wait_ms, 4 * MIN, "seven minutes are more than half above the limit: a fault");
});
test("finality at half speed is found by the growing distance, and a halt takes over from a stall", () => {
  const half = result("fixed_depth", "half_speed"); assert.ok(half.labels[0].detected); assert.deepEqual([...half.causes], ["chain_incident/finality_stall"]);
  assert.deepEqual([...result("fixed_depth", "stall_then_halt").causes].sort(), ["chain_incident/chain_halt", "chain_incident/finality_stall"]);
});
test("a wider allowance finds the same stall later", () => { const at = (n) => result("fixed_depth", "stall", { finality_missed: n }).labels[0].latency_ticks; assert.ok(at(2) < at(5)); assert.equal(KINDS.length, 8); });
test("a stall that one lineage alone reports is withheld, and ends when finality moves again", () => {
  for (const name of ["epochs", "certificates", "fixed_depth", "slow_blocks"]) { const r = result(name, "nodes_share_upstream"); assert.equal(r.quiet.alarmed, 0); assert.ok(r.quiet.abstained > 0, name); assert.deepEqual([...r.causes], ["insufficient_evidence/finality_seen_by_one_source"]); }
  assert.deepEqual([...result("few_updates", "nodes_share_upstream").causes], ["insufficient_evidence/finality_rhythm_not_established"]);
});
test("two nodes that now share an upstream are one witness, whatever they were during calibration", () => {
  for (const name of ["epochs", "certificates", "slow_blocks"]) for (const kind of Object.keys(UPSTREAMS_MERGE)) {
    const r = result(name, kind); assert.equal(r.quiet.alarmed, 0, `${name} ${kind}`); assert.deepEqual([...r.causes], ["insufficient_evidence/finality_seen_by_one_source"], `${name} ${kind}`);
  }
});
test("a chain that slows down while finality keeps pace has no finality stall: too few blocks were made", () => {
  for (const name of ["epochs", "rollup_on_epochs", "certificates", "few_updates"]) { const { causes } = result(name, CHAIN_SLOWS); assert.ok(![...causes].some((c) => c.includes("finality")), `${name}: ${[...causes]}`); }
});
test("finality that nobody reports for a while is not a stall", () => {
  for (const name of Object.keys(RHYTHMS)) for (const seed of ["test-1", "b", "c"]) { const x = finalityScenario({ rhythm: name, kind: MARKS_MISSING, seed }), usual = finalityScenario({ rhythm: name, kind: "quiet", seed }), q = (s) => score(s, runScenario(s)).quiet; assert.ok(q(x).alarmed <= q(usual).alarmed, `${name} ${seed}`); assert.equal(q(x).abstained, 0); }
});
test("the limits are exact: at a limit it is still ordinary, one step later it is not", () => {
  assert.equal(rhythm(every(1).filter((i) => i < 50 || i > 54)).wait_ms, 7 * MIN, "a wait of six minutes is exactly half above the limit of four, and belongs to the tail");
  const at = (n) => result(n, "stall").labels[0].latency_ticks; assert.equal(at("fixed_depth"), 4); assert.equal(at("certificates"), 4);
});
test("a stall is still reported when it outlasts the stored head history", () => {
  const ticks = LIMITS.heads + 60, x = finalityScenario({ rhythm: "certificates", kind: "stall", seed: "test-1", lasts: ticks, ticks }), verdicts = runScenario(x).events.filter((e) => e.kind === "verdict").slice(-20, -1); // the last tick is the recovery
  assert.deepEqual([...new Set(verdicts.map((e) => e.cause))], ["finality_stall"]);
});
