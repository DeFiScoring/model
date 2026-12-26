import test from "node:test";
import assert from "node:assert/strict";
import { decodeCeiling, loadScenario, machineFor, report } from "../../benchmarks/scaling/cli.mjs";
import { breakEvenHours, decide, perAccepted, sensitivity, yearlyCost } from "../../benchmarks/scaling/economics.mjs";
import { makeMix, replay, sweep } from "../../benchmarks/scaling/replay.mjs";
import { analytic, generator, meanLoss, normalCdf, simulate, tailIndex, wilson } from "../../benchmarks/scaling/stress.mjs";
import { loadCandidates, loadHosts } from "../../benchmarks/hardware/manifest.mjs";

const near = (a, b, e = 1e-9) => assert.ok(Math.abs(a - b) <= e, `${a} is not near ${b}`);
const P = { drift: 0, vol: 0.8, years: 0.25, barrier: 0.6 };

test("the normal distribution matches published values", () => {
  near(normalCdf(0), 0.5); near(normalCdf(1), 0.8413447460685429, 1e-13); near(normalCdf(-1.959963984540054), 0.025, 1e-13);
  near(normalCdf(-3), 0.0013498980316300957, 1e-15); near(normalCdf(-6), 9.865876450376981e-10, 1e-21); near(normalCdf(3) + normalCdf(-3), 1, 1e-15);
});

test("Monte Carlo agrees with the closed form and repeats exactly from its seed", () => {
  for (const kind of ["terminal", "touch"]) {
    const a = simulate({ kind, params: P, seed: "s1", tolerance: 0.006 });
    assert.deepEqual([a.converged, a.analytic_inside, a.reason], [true, true, "converged"], kind);
    assert.ok(a.half_width <= 0.006);
    assert.deepEqual(simulate({ kind, params: P, seed: "s1", tolerance: 0.006 }), a);
    assert.notEqual(simulate({ kind, params: P, seed: "s2", tolerance: 0.006 }).estimate, a.estimate);
  }
  assert.ok(analytic.touch(P) > analytic.terminal(P));
  assert.throws(() => simulate({ kind: "touch", params: { ...P, barrier: 2 }, seed: "s", tolerance: 0.1 }), { code: "bad_stress" });
});

test("too few paths is not convergence, and zero hits is not zero risk", () => {
  const r = simulate({ kind: "terminal", params: P, seed: "s", tolerance: 1e-4, max_paths: 1 << 14 });
  assert.deepEqual([r.converged, r.reason, r.paths], [false, "path_limit", 1 << 14]);
  assert.ok(wilson(0, 1000).high > 0.003);
});

test("each block has its own stream", () => {
  const first = (...a) => generator(...a).uniform();
  assert.equal(first("s", "a", 0), first("s", "a", 0));
  assert.equal(new Set([first("s", "a", 0), first("s", "a", 1), first("s", "b", 0), first("t", "a", 0)]).size, 4);
});

test("a heavy tail gives no mean instead of a false interval", () => {
  const g = generator("tail", "pareto", 0), pareto = (a) => Array.from({ length: 20000 }, () => g.uniform() ** (-1 / a));
  const heavy = pareto(1.5), light = pareto(6);
  assert.ok(Math.abs(tailIndex(heavy) - 1.5) < 0.4);
  assert.deepEqual([meanLoss(heavy).mean, meanLoss(heavy).status], [null, "unstable_tail"]);
  assert.equal(meanLoss(light).status, "ok");
  near(meanLoss(light).mean, 6 / 5, 0.02);
  assert.equal(meanLoss([1, 2, 3]).status, "too_few_losses");
});

const M = (o = {}) => ({ memory_bytes: 100, storage_bytes_per_s: 10, max_queue: 10, workers: { inference: 1, simulation: 1, node_io: 1 }, models: { a: { weights_bytes: 60, own_bytes: 10 }, b: { weights_bytes: 60, own_bytes: 10 }, big: { weights_bytes: 95, own_bytes: 10 } }, ...o });
const T = (id, model, at_ms, o = {}) => ({ id, queue: "inference", model, at_ms, service_ms: 1000, ...o });

test("a model that does not fit is refused, and swaps cost load time", () => {
  const r = replay([T("1", "a", 0), T("2", "a", 0), T("3", "b", 0), T("4", "big", 0), T("5", "none", 0)], M());
  assert.deepEqual(r.refused.map((x) => x.reason), ["memory_overflow", "unknown_model"]);
  assert.deepEqual([r.swaps, r.load_ms, r.span_ms, r.peak_bytes], [2, 12000, 15000, 70]);
  assert.equal(replay([T("1", "a", 0), T("2", "b", 0), T("3", "a", 0)], M()).swaps, 3);
  assert.equal(replay([T("1", "a", 0), T("2", "b", 0), T("3", "a", 0)], M({ memory_bytes: 140 })).swaps, 2, "both stay resident when they fit");
  assert.equal(replay([T("1", "a", 0)], M({ storage_bytes_per_s: 1 })).load_ms, 60000, "slow storage");
  assert.throws(() => replay([], [M(), M()]), { code: "independent_machines_cannot_pool" });
});

test("two requests for one model share weights and wait when memory is full", () => {
  const two = { workers: { inference: 2, simulation: 1, node_io: 1 } };
  assert.equal(replay([T("1", "a", 0), T("2", "a", 0)], M({ ...two, memory_bytes: 80 })).peak_bytes, 80);
  const tight = replay([T("1", "a", 0), T("2", "a", 0)], M({ ...two, memory_bytes: 79 }));
  assert.deepEqual([tight.peak_bytes, tight.queues.inference.done, tight.queues.inference.wait_ms_p95 > 0], [70, 2, true]);
});

test("a flooded simulation queue does not delay inference", () => {
  const sims = Array.from({ length: 30 }, (_, i) => ({ id: `s${i}`, queue: "simulation", at_ms: 0, service_ms: 5000 }));
  const alone = replay([T("1", "a", 0)], M()), both = replay([T("1", "a", 0), ...sims], M());
  assert.deepEqual(both.queues.inference.wait_ms_p95, alone.queues.inference.wait_ms_p95);
  assert.equal(both.queues.simulation.refused, 20);
  assert.equal(replay(sims.slice(0, 1), M({ workers: { inference: 1, simulation: 0, node_io: 1 } })).refused[0].reason, "no_worker");
});

test("the sweep keeps the same tasks and finds where the queue saturates", () => {
  const mix = { seed: "m", hours: 1, per_hour: 100, shapes: [{ name: "x", queue: "inference", share: 1, service_ms: 10000, model: "a" }] };
  const tasks = makeMix(mix);
  assert.deepEqual(makeMix(mix), tasks);
  const s = sweep({ tasks, machine: M({ max_queue: 1000 }), levels: [0.5, 1, 4, 16], max_wait_p95_ms: 60000 });
  assert.ok(s.saturates_at > 0.5 && s.bottleneck.includes("inference"));
  assert.ok(s.rows.every((r) => r.queues.inference.done === 100));
});

const own = { price: 3000, residual_share: 0.25, years: 3, active_watts: 100, idle_watts: 10, active_hours: 1000, kwh_price: 0.2, storage_gb: 100, storage_growth_gb: 100, storage_gb_price: 0.02, egress_gb: 0, egress_gb_price: 0, review_hours: 10, review_hourly: 60 };

test("yearly cost counts idle power, storage growth and review, and never fills a gap with zero", () => {
  const c = yearlyCost(own, "owned");
  near(c.parts.depreciation, 750); near(c.parts.energy, (100 + 77.6) * 0.2); near(c.parts.storage, 36); near(c.parts.review, 600);
  near(perAccepted(c, 10), c.total / 10);
  assert.equal(perAccepted(c, 0), null);
  const gap = yearlyCost({ ...own, idle_watts: null, review_hours: undefined }, "owned");
  assert.deepEqual([gap.total, gap.missing, perAccepted(gap, 10)], [null, ["idle_watts", "review_hours"], null]);
  assert.equal(yearlyCost({ ...own, hourly: 2, egress_gb: 10, egress_gb_price: 0.1 }, "hourly").parts.rental, 2000);
});

test("break-even uses equal accepted work, and can be never", () => {
  const b = { price: 3000, residual_share: 0, years: 3, active_watts: 0, idle_watts: 0, kwh_price: 0, hourly: 2, speed_ratio: 1 };
  assert.deepEqual(breakEvenHours(b), { hours: 500, status: "known" });
  assert.equal(breakEvenHours({ ...b, speed_ratio: 4 }).hours, 2000);
  assert.equal(breakEvenHours({ ...b, hourly: 0.1 }).status, "never_within_a_year");
  assert.equal(breakEvenHours({ ...b, kwh_price: 5, active_watts: 1000 }).status, "never_within_a_year");
  assert.equal(breakEvenHours({ ...b, price: null }).status, "unknown");
  const s = sensitivity((x) => breakEvenHours(x).hours, b, { hourly: [1, 4] });
  assert.deepEqual(s.rows, [{ input: "hourly", low: 1, high: 4, at_low: 1000, at_high: 250 }]);
});

test("a purchase needs parity, a bottleneck, a benefit and tried software fixes; speed is not a reason", () => {
  const all = { all_measured: true, quality_parity: true, bottleneck: "inference", current_cost: 10, proposed_cost: 5, service_benefit: null, software_fixes_tried: true };
  assert.deepEqual(decide(all), { action: "buy", missing: [], needs: "human_approval" });
  assert.equal(decide({ ...all, software_fixes_tried: false }).action, "optimize");
  assert.equal(decide({ ...all, proposed_cost: 11, service_benefit: "private work can run locally" }).action, "buy");
  for (const o of [{ quality_parity: false }, { bottleneck: null }, { all_measured: false }, { proposed_cost: 11 }, { current_cost: null }]) assert.equal(decide({ ...all, ...o, token_rate: 1000 }).action, "defer");
});

test("the committed report is assumed, defers, and leaves unknown hosts unknown", () => {
  const r = report();
  assert.deepEqual([r.evidence, r.decision.action], ["assumed", "defer"]);
  const old = r.hosts.find((h) => h.host === "existing-workstation");
  assert.deepEqual([old.replay, old.break_even, old.memory], [null, null, "unknown"]);
  assert.equal(r.hosts.find((h) => h.host === "mac-studio-m5-max-128").break_even, null, "no price, no break-even");
  const s = loadScenario(), c = loadCandidates().candidates, h = loadHosts().hosts;
  assert.equal(machineFor(h[0], c, s), null);
  assert.equal(decodeCeiling(c[0], h[0]), null);
});

test("the throughput bench finishes every task and every answer, so its rates count real work", async () => {
  const { answers, reservations } = await import("../../benchmarks/scaling/throughput.mjs");
  const r = await reservations(20), a = await answers(4, 6);
  assert.deepEqual([r.done, a.done], [20, 4]);
});
