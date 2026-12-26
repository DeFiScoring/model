// Every defect that an independent adversarial review reproduced, as a test.
import test from "node:test";
import assert from "node:assert/strict";
import { alertReadings, chainRecords } from "../../../src/domain/anomalies/adapters.mjs";
import { calibrate } from "../../../src/domain/anomalies/calibrate.mjs";
import { configure } from "../../../src/domain/anomalies/config.mjs";
import { score, summarize } from "../../../src/domain/anomalies/evaluate.mjs";
import { iso, time } from "../../../src/domain/anomalies/observation.mjs";
import { PROVIDERS, TICK } from "../../../src/domain/anomalies/synthetic.mjs";
import { LIMITS } from "../../../src/domain/anomalies/state.mjs";
import { atTick, custom, dev, kinds, live, of, run, started, SUBJECT } from "./support.mjs";

const P = (...n) => Object.fromEntries(n.map((x) => [x, PROVIDERS[x]])), ABC = P("feed.a", "feed.b", "feed.c");
const scale = (v, f) => (Number(v) * f).toFixed(8), plus = (t, ms) => iso(time(t) + ms), on = (x) => x.si === 0;
const add = (x, ...more) => ({ ...x, records: [...x.records, ...more] });
const only = (r, ...allowed) => assert.deepEqual([...new Set(kinds(r))].filter((k) => !allowed.includes(k)), []);
const has = (r, ...want) => { for (const k of want) assert.ok(kinds(r).includes(k), `${k} not in ${[...new Set(kinds(r))]}`); };
const never = (r, prefix) => assert.ok(!kinds(r).some((k) => k.startsWith(prefix)), `${prefix} in ${[...new Set(kinds(r))]}`);
const apart = (o, x) => ({ ...o, effective_at: iso(x.t + ({ "feed.b": 700, "feed.c": 1_300 }[x.provider] ?? 0)) });
const fixed = (x, provider, i, late, f = 1.0000001) => { const o = x.records.find((r) => r.provider === provider && r.subject === "market.one" && r.effective_at === atTick(i)); return { ...o, id: `${o.id}.fix`, revision: 1, correction_of: o.id, correction_reason: "reason.x", value: scale(o.value, f), collected_at: atTick(i + late), first_known_at: plus(atTick(i + late), 1) }; };
const NONE = "none/null";

test("H1 feeds that never read at the same instant are still compared", () => {
  has(run(custom({ providers: ABC, level: ({ i, si }) => (si === 0 && i >= 30 ? -500_000 : 0), reading: apart })), "legitimate_change/independent_agreement");
  const r = run(custom({ providers: ABC, reading: (o, x) => ({ ...apart(o, x), value: x.provider === "feed.c" && on(x) && x.i >= 30 ? scale(o.value, 10) : o.value }) }));
  has(r, "provider_incident/diverging"); assert.notEqual(of(r, 50).last_valid.provider, "feed.c");
});
test("H1 without a known spread between sources there is no verdict and no valid value", () => {
  const r = run(custom({ providers: P("feed.a", "feed.b"), reading: (o, x) => ((x.provider === "feed.b") === (Math.abs(x.i) % 2 === 1) ? { ...o, effective_at: iso(x.t) } : null) }, { calibration: 300 }));
  only(r, "insufficient_evidence/no_comparison_scale"); assert.equal(of(r, 40).last_valid, null);
});
test("H2 a slower feed is not blamed for a move after its last reading, and cannot outvote the fresh one", () => {
  const slow = (names) => (o, x) => (names.includes(x.provider) && ((x.i % 10) + 10) % 10 ? null : o), level = ({ i, si }) => (si === 0 && i >= 31 ? 30_000 : 0);
  const a = run(custom({ level, reading: slow(["feed.c"]) }, { calibration: 700 })); never(a, "provider"); has(a, "legitimate_change/independent_agreement");
  const b = run(custom({ providers: ABC, level, reading: slow(["feed.b", "feed.c"]) }, { calibration: 700 })); never(b, "provider"); has(b, "insufficient_evidence/other_sources_not_current", "legitimate_change/independent_agreement");
});
test("H3 silence about finality is not a finality stall", () => only(run(custom({ finals: (f, x) => (x.i >= 20 ? null : f) })), NONE));
test("H4 a shared failure needs an independent source without it", () => {
  for (const change of [{ unit: "unit.other" }, { completeness: { received: 50, expected: 100 } }]) {
    const r = run(custom({ providers: P("feed.a", "feed.d"), reading: (o, x) => (on(x) && x.i >= 20 && x.i < 30 ? { ...o, ...change } : o) }));
    never(r, "shared"); has(r, "insufficient_evidence/no_independent_contrast");
  }
});

test("H5 a restatement never rests on less history than the first verdict", () => {
  const again = (n) => (o, x) => (x.provider === "feed.b" && on(x) && x.i >= 20 && x.i < 55 ? n(o) : o);
  const cases = {
    dense: [custom({ reading: (o, x) => (x.provider === "feed.b" ? [0, 10, 20, 30, 40, 50].map((s) => ({ ...o, id: `${o.id}.s${s}`, effective_at: plus(o.effective_at, s * 1000), collected_at: plus(o.effective_at, s * 1000 + 2000), first_known_at: plus(o.effective_at, s * 1000 + 3000) })) : o) }), 20, 38],
    repeats: [custom({ reading: again((o) => [o, ...Array.from({ length: 6 }, (_, k) => ({ ...o, id: `${o.id}.again${k}`, first_known_at: plus(o.first_known_at, k * 1000 + 3000), collected_at: plus(o.collected_at, k * 1000 + 3000) }))]) }), 21, 36],
    clocks: [custom({ reading: again((o) => Array.from({ length: 6 }, (_, k) => ({ ...o, id: `${o.id}.${k}`, effective_at: plus(o.effective_at, 3_600_000 + k * 1000) }))) }), 21, 36],
    polls: [custom({ heads: (h, x) => (x.i >= 10 && x.i < 14 ? { ...h, block: x.blockAt(x.tickTime(10)) } : x.i >= 14 && x.i < 40 ? null : x.i === 40 ? Array.from({ length: 130 }, (_, k) => ({ ...h, id: `${h.id}.${k}`, block: x.blockAt(x.tickTime(10)), first_known_at: plus(h.first_known_at, k) })) : h) }), 14, 27],
  };
  for (const [name, [x, i, late]] of Object.entries(cases)) {
    const said = run(add(x, fixed(x, "feed.a", i, late))).restatements.filter((e) => e.subject === SUBJECT);
    assert.ok(said.length || name === "polls", name); assert.deepEqual(said.filter((e) => e.outcome === "changed").map((e) => `${e.before.cause}->${e.after.cause}`), [], name);
    if (["dense", "repeats", "clocks"].includes(name)) assert.ok(said.some((e) => e.reason === "history_no_longer_stored" && e.after === null && e.before), name);
  }
});

const bogus = (r, i, o = {}) => ({ ...r, id: `chain.flood.${i}`, source: "node.evil", upstream: null, basis: "reported", orphaned: [`0x${String(i).padStart(12, "0")}`], block: { ...r.block, hash: "0xabababababab" }, first_known_at: plus(r.first_known_at, 120_000), collected_at: plus(r.first_known_at, 120_000), ...o });
test("H6 unknown or noisy sources cannot remove a proven reorganization", () => {
  const x = dev("reorganization"), r = x.records.find((y) => y.event === "reorg"), want = kinds(run(x)), flood = (o) => Array.from({ length: 80 }, (_, i) => bogus(r, i, o));
  const strangers = run(add(x, ...flood())); assert.deepEqual(kinds(strangers), want); assert.equal(strangers.engine.stats().refused.source_not_calibrated, 80);
  const noisy = run(add(x, ...flood({ source: r.source, upstream: r.upstream }))); assert.deepEqual(kinds(noisy), want);
  assert.ok(![...strangers.restatements, ...noisy.restatements].some((e) => e.before?.category === "chain_incident" && e.outcome === "changed"));
  assert.deepEqual(kinds(run(add(x, { ...r, id: "chain.other", source: "node.y", upstream: "up.nodes-y", basis: "reported", block: { ...r.block, hash: "0xabababababab" }, first_known_at: r.collected_at }))), want, "a weaker report of the same block changes nothing");
});
test("H7 two reports confirm a removed block only when both name it", () => {
  const x = dev("unconfirmed_reorganization"), r = x.records.find((y) => y.event === "reorg"), other = { ...r, id: "chain.y.reorg.1", source: "node.y", upstream: "up.nodes-y" };
  never(run(add(x, { ...other, orphaned: ["0x1111111111111111"] })), "chain_incident"); has(run(add(x, other)), "chain_incident/reorganization");
});
test("M9 a linked claim counts only from a calibrated source or our own replay", () => {
  const x = dev("unconfirmed_reorganization"), r = x.records.find((y) => y.event === "reorg"), from = (source) => run({ ...x, records: x.records.map((q) => (q === r ? { ...r, source, upstream: null, basis: "linked" } : q)) });
  never(from("node.evil"), "chain_incident"); has(from("replay.local"), "chain_incident/reorganization");
});

test("H8 names that every object has are refused", () => {
  const x = custom({}), s = started(x), o = live(x).find((r) => r.type === "observation"), h = live(x).find((r) => r.event === "head");
  assert.equal(s.engine.push({ ...o, id: "evil", provider: "constructor" }).reason, "malformed:provider"); assert.equal(s.engine.push({ ...h, id: "evil", source: "constructor" }).reason, "malformed:source");
  const bad = { ...h, id: "evil", network: "constructor" }; assert.equal(s.engine.push(bad).reason, "malformed:network");
  assert.equal(calibrate(add(x, bad).records, { ...x.calibration, config: configure() }).digest, s.calibration.digest);
});
test("H9 unknown networks take no memory", () => {
  const x = custom({}), h = live(x).find((r) => r.event === "head"), o = live(x).find((r) => r.type === "observation");
  const size = (n) => { const s = started(x, { over: { max_subjects: 40 } }); for (let i = 0; i < n; i++) s.engine.push(i % 2 ? { ...h, id: `h.${i}`, network: `net.n${i}` } : { ...o, id: `o.${i}`, network: `net.m${i}` }); s.engine.advance(atTick(5)); return [s.engine.snapshot().length, s.engine.stats().refused]; };
  const [small] = size(200), [large, refused] = size(6_000);
  assert.ok(large < small * 1.02, `${small} ${large}`); assert.equal(refused.source_not_calibrated, 3_000); assert.equal(refused.too_many_networks, 3_000 - (LIMITS.networks - 1));
});
test("H10 a correction without effect does not clear an alert that rests on a further finding", () => {
  const base = dev("reorganization"), r0 = base.records.find((r) => r.event === "reorg"), i0 = Math.round((time(r0.effective_at) - time(base.start)) / TICK);
  const x = { ...base, records: base.records.map((o) => (o.provider === "feed.c" && o.subject === "market.one" && time(o.effective_at) >= time(atTick(i0 - 3)) ? { ...o, unit: "unit.other" } : o)) };
  const r = run(add(x, fixed(x, "feed.a", i0 + 2, 4))), at = atTick(i0 + 3), v = of(r, i0 + 3);
  assert.equal(v.category, "chain_incident"); assert.ok(v.findings.some((f) => f.cause === "unit_change"));
  const readings = alertReadings(r.events, { subject: SUBJECT, category: "provider_incident" }).filter((q) => q.at === at);
  assert.ok(readings.length > 1); assert.ok(readings.every((q) => q.value === "1"));
});

test("H11 a model revision needs a named model, an overlap that explains the move, and no rival", () => {
  const lost = run(custom({ reading: (o, x) => { const bad = x.provider === "feed.b" && on(x) && x.i >= 20; return { ...o, model_revision: bad ? null : "model.v1", value: bad ? scale(o.value, 1.05) : o.value }; } }));
  never(lost, "model"); has(lost, "provider_incident/missing_metadata");
  const step = (told, real) => run(custom({ providers: P("feed.a"), reading: (o, x) => {
    const m = { ...o, model_revision: "model.v1" };
    if (x.i >= 20) return { ...m, model_revision: "model.v2", value: scale(o.value, real) };
    return x.i === 19 ? [m, { ...m, id: `${o.id}.r1`, revision: 1, correction_of: o.id, correction_reason: "reason.x", model_revision: "model.v2", value: scale(o.value, told), collected_at: plus(o.collected_at, TICK), first_known_at: plus(o.first_known_at, TICK) }] : m;
  } }));
  const small = step(1.009, 0.8); never(small, "model_revision"); has(small, "unknown/model_change_not_separated"); has(step(0.8, 0.8), "model_revision/model_revision");
  const rival = run(custom({ providers: P("feed.a", "feed.b"), reading: (o, x) => ({ ...o, upstream: x.provider === "feed.b" ? null : o.upstream, model_revision: x.provider === "feed.a" && x.i >= 20 ? "model.v2" : "model.v1", value: x.i >= 20 ? scale(o.value, 1.05) : o.value }) }));
  never(rival, "model_revision"); has(rival, "unknown/model_and_level_changed");
});

test("M1 one impossible chain height blames no feed", () => {
  const x = custom({}), h = x.records.find((r) => r.event === "head" && r.source === "node.x"), t = plus(atTick(20), 4_000), bad = { ...h, id: "chain.bad", block: { ...h.block, number: 90_000_000, hash: "0xdeadbeefdeadbeef" }, effective_at: t, collected_at: t, first_known_at: t };
  only(run(add(x, bad)), NONE); only(run(add(x, { ...bad, source: "node.evil", upstream: null })), NONE);
});
test("M2 nodes that alternate between two old blocks do not make a halted chain advance", () => {
  const x = dev("chain_halt"), heads = x.records.filter((r) => r.event === "head").map((r) => r.block), held = heads.find((b) => heads.filter((c) => c.hash === b.hash).length > 4), n = {};
  const r = run({ ...x, records: x.records.map((q) => (q.event === "head" && q.block.hash === held.hash && (n[q.source] = (n[q.source] ?? 0) + 1) % 2 === 0 ? { ...q, block: { ...held, number: held.number - 1, hash: "0x9999999999999999" } } : q)) });
  assert.deepEqual(kinds(r), kinds(run(x)));
});
test("M3 a halt is not claimed against feeds that show newer blocks", () => {
  const r = run(custom({ heads: (h, x) => (x.i >= 20 ? { ...h, block: x.blockAt(x.tickTime(20)) } : h) }));
  never(r, "chain_incident"); has(r, "unknown/chain_state_conflict");
});
test("M4 one gap in the calibration metadata does not switch off the identity check", () => {
  const r = run(custom({ reading: (o, x) => (on(x) && x.provider === "feed.a" && x.i === -50 ? { ...o, protocol: null } : x.provider === "feed.c" && x.i >= 20 && x.i < 30 ? { ...o, protocol: "protocol.other" } : o) }));
  has(r, "provider_incident/identity_conflict");
  only(run(custom({ reading: (o, x) => (x.provider === "feed.c" ? { ...o, protocol: "protocol.other" } : o) })), "insufficient_evidence/protocol_not_established");
});
test("M5 a provider that says it moved to a shared upstream no longer corroborates", () => {
  const r = run(custom({ providers: P("feed.a", "feed.b"), level: ({ i, si }) => (si === 0 && i >= 20 ? 30_000 : 0), reading: (o, x) => (x.provider === "feed.b" && x.i >= 0 ? { ...o, upstream: "up.one" } : o) }));
  never(r, "legitimate"); has(r, "insufficient_evidence/dependent_observations");
});
test("M6 an old revision that arrives late corrects nothing", () => {
  const r = run(custom({ reading: (o, x) => (x.provider === "feed.c" && on(x) && x.i === 20 ? [{ ...o, value: scale(o.value, 1.02), collected_at: plus(o.collected_at, 3 * TICK), first_known_at: plus(o.first_known_at, 3 * TICK) }, { ...o, id: `${o.id}.r1`, revision: 1, correction_of: o.id, correction_reason: "reason.x" }] : o) }));
  only(r, NONE);
});
test("M7 a constant offset is normal, and a mirror does not shrink the usual spread", () => {
  only(run(custom({ reading: (o, x) => (x.provider === "feed.b" ? { ...o, value: scale(o.value, 1.003) } : o) })), NONE);
  const wide = (x) => (((x.i * 7919) % 101 + 101) % 101 - 50) * 60, spread = (names) => run(custom({ providers: P(...names), reading: (o, x) => (x.provider === "feed.b" ? { ...o, value: scale(o.value, 1 + wide(x) / 1e6) } : o) })).calibration.subjects[SUBJECT].divergence_ppm;
  assert.equal(spread(["feed.a", "feed.b", "feed.d"]), spread(["feed.a", "feed.b"]));
});
test("M8 feeds without enough calibration cannot outvote a calibrated one", () => {
  const late = (x) => x.provider !== "feed.a", r = run(custom({ providers: ABC, reading: (o, x) => (late(x) && x.i < -14 ? null : late(x) && on(x) && x.i >= 5 ? { ...o, value: scale(o.value, 1.05) } : o) }));
  assert.ok(!r.verdicts.some((v) => v.subject === SUBJECT && v.category === "provider_incident" && v.providers.includes("feed.a")));
});
test("M10 records of two networks never collide, and arrival order does not choose between two with one ID", () => {
  const incidents = [{ kind: "reorg", replaced_by: ["0x2222222222"], ancestor: 5, orphaned: ["0x1111111111"] }], ids = ["net.synthetic", "net.other"].map((network) => chainRecords({ snapshot: () => ({ incidents }) }, { network, source: "replay.local", upstream: null, known_at: () => atTick(1), block: (hash) => ({ number: 9, hash, time: atTick(0) }) })[0].id);
  assert.notEqual(ids[0], ids[1]);
  const x = dev("quiet"), rows = live(x), i = rows.findIndex((r) => r.type === "observation"), o = rows[i], clash = { ...o, value: scale(o.value, 1.5) }, go = (...two) => run(x, { order: [...rows.slice(0, i), ...two, ...rows.slice(i + 1)] });
  const a = go(o, clash), b = go(clash, o); assert.equal(a.engine.digest(), b.engine.digest()); assert.equal(a.engine.stats().refused.id_reused, 1);
});
test("M11 one record from the far future does not close the present", () => {
  const x = custom({}), rows = live(x), bomb = (o) => ({ ...rows.find((r) => r.type === "observation"), id: "bomb", first_known_at: plus(atTick(0), 5 * 86_400_000), ...o });
  for (const o of [{}, { network: "net.other" }]) { const s = started(x); s.engine.push(bomb(o)); for (const r of rows) assert.equal(s.engine.push(r).ok, true); }
  const s = started(x); s.engine.push(bomb({ provider: "feed.a", upstream: "up.one" })); assert.equal(s.engine.decided(), atTick(0)); s.engine.push(bomb({ id: "bomb.d", provider: "feed.d", upstream: "up.one" })); assert.equal(s.engine.decided(), atTick(0), "a mirror confirms nothing");
  s.engine.push(bomb({ id: "bomb.x", provider: "feed.b", upstream: "up.one", first_known_at: atTick(30) })); assert.equal(s.engine.decided(), atTick(0), "nor does another feed that names the same upstream");
  s.engine.push(bomb({ id: "bomb.b", provider: "feed.b", upstream: "up.two", first_known_at: atTick(30) })); assert.equal(s.engine.decided(), atTick(28), "a real gap needs two sources");
});
test("M12 a reorganization recomputes only the subjects that used a removed block", () => {
  const x = dev("quiet"), re = dev("reorganization").records.find((r) => r.event === "reorg"), many = Array.from({ length: 30 }, (_, i) => ({ ...bogus(re, i, { source: "node.x", upstream: "up.nodes-x" }), effective_at: atTick(1), collected_at: atTick(40 + i), first_known_at: atTick(40 + i) }));
  assert.equal(run(add(x, ...many)).restatements.length, 0);
});

test("L1 a real unit change is still reported beside a chain halt", () => {
  const x = dev("chain_halt"), r = run({ ...x, records: x.records.map((q) => (q.provider === "feed.c" && time(q.effective_at) >= time(atTick(15)) ? { ...q, unit: "unit.other" } : q)) });
  assert.ok(r.verdicts.some((v) => v.cause === "chain_halt" && v.findings.some((f) => f.cause === "unit_change")));
});
test("L3 the earlier level survives a fault", () => {
  const r = run(custom({ providers: P("feed.a"), reading: (o, x) => (on(x) && x.i >= 20 && x.i < 32 ? { ...o, unit: "unit.other" } : o) })); never(r, "insufficient_evidence/insufficient_history"); has(r, "provider_incident/unit_change");
});
test("L4 malformed records do not shape the calibration", () => {
  const x = custom({}), clean = calibrate(x.records, { ...x.calibration, config: configure() }), row = x.records.find((r) => r.provider === "feed.b"), { block: _b, ...noBlock } = row;
  assert.equal(calibrate([...x.records, { ...row, id: "BAD ID", upstream: "up.nine" }, noBlock], { ...x.calibration, config: configure() }).digest, clean.digest);
});

test("the score counts what a reader would call wrong", () => {
  const V = (i, category, o = {}) => ({ kind: "verdict", subject: "S", at: atTick(i), category, cause: null, certainty: "high", findings: [], ...o }), lab = (subject, a, b, category, o) => ({ subject, from: atTick(a), to: atTick(b), category, ...o });
  const go = (labels, events) => summarize([score({ family: "f", seed: "1", labels }, { events, tick_ms: TICK })]).overall, all = (f) => Array.from({ length: 80 }, (_, i) => f(i + 1)), inc = lab("S", 30, 40, "provider_incident");
  const loud = go([inc], all((i) => V(i, "provider_incident"))); assert.equal(loud.precision.k, 0, "an alarm that was already on detects nothing"); assert.ok(loud.tick_precision.rate < 0.2);
  assert.deepEqual([go([inc, lab("S2", 30, 40, "provider_incident")], all((i) => V(i, i > 30 && i <= 40 ? "provider_incident" : "none"))).recall].map((r) => [r.k, r.n])[0], [1, 2]);
  assert.equal(go([lab("S", 30, 55, "chain_incident")], all((i) => V(i, i === 56 ? "chain_incident" : "none"))).recall.k, 0, "after the end is too late");
  const fix = go([lab("S", 30, 40, "legitimate_change", { corrected_at: 45, corrected: "none" })], [...all((i) => V(i, i > 30 && i <= 40 ? "legitimate_change" : "none")), { kind: "restatement", subject: "S", at: atTick(40), after: { category: "none" } }]).correction_accuracy;
  assert.deepEqual([fix.k, fix.n], [1, 10]);
  assert.equal(go([], all((i) => V(i, "none", { findings: [{ category: "chain_incident" }] }))).false_positive_rate.k, 80);
});
