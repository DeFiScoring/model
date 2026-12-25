// Descriptive risk estimators. Each returns { state, ... }: "estimated",
// "degenerate" or "abstained" with a reason. A gap is never filled, and a
// return is only taken between neighbouring observations on the stated grid.
import * as R from "../replay/lib/rational.mjs";
import { instant } from "../replay/lib/evidence.mjs";
import { prng } from "../replay/lib/prng.mjs";

const abstain = (reason, extra = {}) => ({ state: "abstained", reason, ...extra });
/** Twelve significant digits, so digests do not depend on the last float bits. */
export const sig = (x) => (x === 0 ? 0 : Number(x.toPrecision(12)));
export const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length;
export const variance = (xs) => { const m = mean(xs); return xs.reduce((a, x) => a + (x - m) ** 2, 0) / (xs.length - 1); };

/** points: [{ t, price }], price a positive decimal string or null for a known gap. */
export function onGrid(points, { stepSeconds }) {
  if (!Number.isSafeInteger(stepSeconds) || stepSeconds < 1) throw new TypeError("step_required");
  const ps = points.map((p) => ({ t: instant(p.t), price: p.price === null ? null : R.parse(p.price) })).sort((a, b) => a.t - b.t);
  if (ps.some((p) => p.price && p.price.n <= 0n)) throw new RangeError("non_positive_price");
  if (ps.some((p, i) => i && p.t === ps[i - 1].t)) throw new RangeError("duplicate_time");
  if (ps.some((p) => (p.t - ps[0].t) % (stepSeconds * 1000) !== 0)) throw new RangeError("off_grid_time");
  const expected = ps.length ? (ps.at(-1).t - ps[0].t) / (stepSeconds * 1000) + 1 : 0, held = ps.filter((p) => p.price);
  const pairs = [];
  for (let i = 1; i < held.length; i++) if (held[i].t - held[i - 1].t === stepSeconds * 1000) pairs.push([held[i - 1], held[i]]);
  return { held, pairs, expected, missing: expected - held.length };
}
const coverage = (g) => ({ observations: g.held.length, expected: g.expected, missing: g.missing, returns: g.pairs.length });

export function volatility(points, { stepSeconds, minReturns }) {
  const g = onGrid(points, { stepSeconds }), cov = coverage(g);
  if (!Number.isSafeInteger(minReturns) || minReturns < 2) throw new TypeError("min_returns_required");
  if (g.pairs.length < minReturns) return abstain("too_few_returns", cov);
  const xs = g.pairs.map(([a, b]) => Math.log(R.toNumber(R.div(b.price, a.price))));
  if (g.pairs.every(([a, b]) => R.eq(a.price, b.price)) && g.held.some((p) => !R.eq(p.price, g.held[0].price))) return abstain("movement_only_across_gaps", cov);
  if (g.pairs.every(([a, b]) => R.eq(a.price, b.price))) return { state: "degenerate", reason: "constant_price", value: 0, ...cov, note: "No movement was recorded. A frozen feed looks the same." };
  const sd = Math.sqrt(variance(xs)), n = xs.length;
  return { state: "estimated", unit: `standard deviation of log return per ${stepSeconds} s`, value: sig(sd), standard_error: sig(sd / Math.sqrt(2 * (n - 1))), standard_error_assumes: "independent normal returns", baseline: { name: "mean absolute return, scaled for a normal", value: sig(mean(xs.map(Math.abs)) * Math.sqrt(Math.PI / 2)) }, ...cov };
}

/** Exact largest peak-to-trough fall. Gaps can hide a deeper one, so it is then a lower bound. */
export function maxDrawdown(points, { stepSeconds }) {
  const g = onGrid(points, { stepSeconds }), cov = coverage(g);
  if (g.held.length < 2) return abstain("too_few_observations", cov);
  let peak = g.held[0], best = { dd: R.ZERO, peak, trough: peak };
  for (const p of g.held) { if (R.cmp(p.price, peak.price) > 0) peak = p; const dd = R.sub(R.ONE, R.div(p.price, peak.price)); if (R.cmp(dd, best.dd) > 0) best = { dd, peak, trough: p }; }
  const iso = (t) => new Date(t).toISOString(), first = g.held[0].price, last = g.held.at(-1).price;
  return { state: "estimated", unit: "fraction of peak price", value: R.toString(best.dd), relation: g.missing ? "at_least" : "exact_on_grid", peak_at: iso(best.peak.t), trough_at: iso(best.trough.t), baseline: { name: "fall from first to last", value: R.toString(R.max(R.ZERO, R.sub(R.ONE, R.div(last, first)))) }, ...cov };
}

/** P(X <= k) for X ~ Binomial(n, p). */
export function binomialCdf(k, n, p) {
  if (k < 0) return 0; if (k >= n) return 1; if (p <= 0) return 1; if (p >= 1) return 0;
  let log = n * Math.log1p(-p), total = Math.exp(log); // stays in logs, so large n does not underflow to a wrong zero
  for (let i = 1; i <= k; i++) { log += Math.log((n - i + 1) / i) + Math.log(p) - Math.log1p(-p); total += Math.exp(log); }
  return Math.min(1, total);
}

/**
 * Historical value at risk and expected shortfall of simple losses.
 * level is a decimal string such as "0.95". The tail must hold at least
 * `minTail` observations; there is no extrapolation beyond the sample.
 */
export function historicalTail(losses, { level, minTail, confidence = 0.95 }) {
  const a = R.parse(level), n = losses.length;
  if (R.cmp(a, R.ZERO) <= 0 || R.cmp(a, R.ONE) >= 0) throw new RangeError("level_between_0_and_1");
  if (!Number.isSafeInteger(minTail) || minTail < 1) throw new TypeError("min_tail_required");
  const xs = losses.map((l) => R.parse(l)).sort(R.cmp), mass = R.mul(R.rat(BigInt(n)), R.sub(R.ONE, a)); // expected tail count, exact
  if (R.lt(mass, R.rat(BigInt(minTail)))) return abstain("tail_too_thin", { observations: n, tail_observations: R.toString(mass), needed: minTail, known: n ? { worst_observed: R.toString(xs.at(-1)), meaning: "A lower bound on the largest possible loss. Not a quantile estimate." } : null });
  const at = Number(R.ceil(R.mul(R.rat(BigInt(n)), a))), whole = Number(R.floor(mass));
  let tail = R.sum(xs.slice(n - whole)); // the fraction of the next order statistic makes the tail mass exact
  tail = R.add(tail, R.mul(R.sub(mass, R.rat(BigInt(whole))), xs[n - whole - 1] ?? R.ZERO));
  // Distribution-free interval for the quantile from order statistics.
  const p = R.toNumber(a), miss = (1 - confidence) / 2; let lo = 0, hi = n + 1;
  for (let i = 1; i <= n; i++) if (binomialCdf(i - 1, n, p) <= miss) lo = i;
  for (let i = n; i >= 1; i--) if (1 - binomialCdf(i - 1, n, p) <= miss) hi = i;
  return { state: "estimated", unit: "fraction of starting value lost", level, observations: n, tail_observations: R.toString(mass), value_at_risk: R.toString(xs[at - 1]), expected_shortfall: R.toString(R.div(tail, mass)),
    value_at_risk_interval: { confidence, lower: lo ? R.toString(xs[lo - 1]) : null, upper: hi <= n ? R.toString(xs[hi - 1]) : null, assumes: "independent, identically distributed losses", open_ended: !lo || hi > n }, expected_shortfall_interval: null };
}

/** Rolling one-step check of the historical quantile against a normal baseline. */
export function tailBacktest(losses, { level, window, minTail }) {
  const xs = losses.map((l) => R.toNumber(R.parse(l))), p = R.toNumber(R.parse(level));
  const z = normalQuantile(p), out = { historical: 0, normal_baseline: 0 }; let trials = 0;
  if (historicalTail(losses.slice(0, window), { level, minTail }).state !== "estimated") return abstain("tail_too_thin");
  for (let i = window; i < xs.length; i++) { const w = xs.slice(i - window, i), s = [...w].sort((a, b) => a - b); trials++; if (xs[i] > s[Math.ceil(sig(window * p)) - 1]) out.historical++; if (xs[i] > mean(w) + z * Math.sqrt(variance(w))) out.normal_baseline++; }
  if (!trials) return abstain("nothing_held_out");
  const judge = (k) => ({ exceedances: k, expected: sig(trials * (1 - p)), p_value: sig(Math.min(1, 2 * Math.min(binomialCdf(k, trials, 1 - p), 1 - binomialCdf(k - 1, trials, 1 - p)))) });
  return { state: "estimated", trials, historical: judge(out.historical), normal_baseline: judge(out.normal_baseline), assumes: "exceedances are independent" };
}

/** Standard normal distribution function (Hart-type series and continued fraction). */
export function normalCdf(x) {
  if (Number.isNaN(x)) return NaN; const a = Math.abs(x), d = Math.exp(-a * a / 2) / Math.sqrt(2 * Math.PI); let upper;
  if (a < 3) { let term = a, s = a; for (let k = 1; Math.abs(term) > 1e-18 * s && k < 400; k++) { term *= (a * a) / (2 * k + 1); s += term; } upper = 0.5 - d * s; }
  else if (a > 38) upper = 0; else { let f = 0; for (let k = 120; k >= 1; k--) f = k / (a + f); upper = d / (a + f); }
  return x > 0 ? 1 - upper : upper;
}
export function normalQuantile(p) { if (!(p > 0 && p < 1)) throw new RangeError("probability"); let lo = -40, hi = 40; for (let i = 0; i < 200; i++) { const m = (lo + hi) / 2; if (normalCdf(m) < p) lo = m; else hi = m; } return (lo + hi) / 2; }

/** P(X <= x) for a gamma variable with this shape and rate 1. */
export function gammaCdf(shape, x) {
  if (!(shape > 0 && shape <= 1e9)) throw new RangeError("shape_out_of_range");
  if (x <= 0) return 0;
  const c = [676.5203681218851, -1259.1392167224028, 771.32342877765313, -176.61502916214059, 12.507343278686905, -0.13857109526572012, 9.9843695780195716e-6, 1.5056327351493116e-7];
  const lg = (z) => { let s = 0.99999999999980993; c.forEach((v, i) => { s += v / (z + i + 1); }); const t = z + 7.5; return 0.5 * Math.log(2 * Math.PI) + (z + 0.5) * Math.log(t) - t + Math.log(s) - Math.log(z); };
  const front = Math.exp(shape * Math.log(x) - x - lg(shape));
  if (x < shape + 1) { let t = 1 / shape, s = t; for (let k = 1; k < 1e7 && t > s * 1e-17; k++) { t *= x / (shape + k); s += t; } return Math.min(1, front * s); }
  let b = x + 1 - shape, c0 = 1e300, d = 1 / b, h = d; for (let i = 1; i < 1e7; i++) { const a = -i * (i - shape); b += 2; d = 1 / (a * d + b); c0 = b + a / c0; const step = d * c0; h *= step; if (Math.abs(step - 1) < 1e-15) break; }
  return 1 - front * h;
}
export function gammaQuantile(p, shape) { let lo = 0, hi = shape + 10; while (gammaCdf(shape, hi) < p) hi *= 2; for (let i = 0; i < 1100 && hi - lo > 1e-15 * hi; i++) { const m = (lo + hi) / 2; if (gammaCdf(shape, m) < p) lo = m; else hi = m; } return (lo + hi) / 2; }

/** Pearson correlation of paired returns. Unknown dependence is returned as the full range, never as zero. */
export function correlation(xs, ys, { minPairs, confidence = 0.95 }) {
  if (xs.length !== ys.length) throw new RangeError("length_mismatch");
  if (!Number.isSafeInteger(minPairs) || minPairs < 4) throw new TypeError("min_pairs_required");
  const pairs = xs.map((x, i) => [x, ys[i]]).filter(([x, y]) => x !== null && y !== null), dropped = xs.length - pairs.length, unknown = { interval: { lower: -1, upper: 1 }, pairs: pairs.length, dropped };
  if (pairs.length < minPairs) return abstain("too_few_pairs", unknown);
  const a = pairs.map((p) => p[0]), b = pairs.map((p) => p[1]);
  if (a.every((x) => x === a[0]) || b.every((y) => y === b[0])) return abstain("constant_series", unknown);
  const ma = mean(a), mb = mean(b), r = Math.max(-1, Math.min(1, a.reduce((s, x, i) => s + (x - ma) * (b[i] - mb), 0) / Math.sqrt(a.reduce((s, x) => s + (x - ma) ** 2, 0) * b.reduce((s, y) => s + (y - mb) ** 2, 0))));
  if (Math.abs(r) > 1 - 1e-12) return abstain("collinear_sample", unknown); // the interval formula would claim certainty
  const h = normalQuantile(0.5 + confidence / 2) / Math.sqrt(pairs.length - 3), f = Math.atanh(r);
  return { state: "estimated", unit: "correlation of returns", value: sig(r), interval: { confidence, lower: sig(Math.tanh(f - h)), upper: sig(Math.tanh(f + h)), assumes: "independent pairs, joint normality" }, pairs: pairs.length, dropped, caution: "Calm-period correlation does not bound correlation under stress." };
}

/** Sharp bounds on joint events when only the marginal probabilities are known. */
export function jointBounds(probabilities) {
  const ps = probabilities.map((p) => R.parse(p)); if (!ps.length || ps.some((p) => R.lt(p, R.ZERO) || R.lt(R.ONE, p))) throw new RangeError("probabilities");
  const s = R.sum(ps), k = R.rat(BigInt(ps.length - 1)), str = R.toString;
  return { all: { lower: str(R.max(R.ZERO, R.sub(s, k))), upper: str(ps.reduce(R.min)) }, any: { lower: str(ps.reduce(R.max)), upper: str(R.min(R.ONE, s)) }, assumes: "nothing about dependence", independent_reference: { all: str(ps.reduce(R.mul)), any: str(R.sub(R.ONE, ps.map((p) => R.sub(R.ONE, p)).reduce(R.mul))) } };
}

/** Circular block bootstrap interval for any statistic. Seeded and repeatable. */
export function blockBootstrap(xs, statistic, { seed, block, draws, confidence = 0.95 }) {
  if (!Number.isSafeInteger(seed) || !(block >= 1 && block <= xs.length) || !(draws >= 100)) throw new TypeError("seed_block_and_draws_required");
  const r = prng(seed), n = xs.length, out = [];
  if (!Number.isSafeInteger(block) || Math.floor(n / block) < 8) throw new RangeError("at_least_eight_blocks_required");
  for (let d = 0; d < draws; d++) { const s = []; while (s.length < n) { const at = r.int(0, n - 1); for (let i = 0; i < block && s.length < n; i++) s.push(xs[(at + i) % n]); } out.push(statistic(s)); }
  out.sort((a, b) => a - b); const q = (p) => sig(out[Math.min(draws - 1, Math.max(0, Math.ceil(p * draws) - 1))]);
  return { seed, block, draws, confidence, lower: q((1 - confidence) / 2), upper: q((1 + confidence) / 2) };
}
