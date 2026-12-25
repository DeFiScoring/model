// Monte Carlo stress runs checked against closed-form answers (#32).
import { digest } from "../../src/lib/canonical.mjs";
import { fail } from "../../src/lib/errors.mjs";

/** The seed of every block is a digest of the run seed, the stream name and the block number, so blocks can run in any order. */
export function generator(seed, stream, block) {
  const h = digest({ seed, stream, block });
  let [a, b, c, d] = [0, 8, 16, 24].map((i) => Number.parseInt(h.slice(i, i + 8), 16) >>> 0);
  const rotl = (x, k) => ((x << k) | (x >>> (32 - k))) >>> 0;
  const next = () => {                                   // xoshiro128**
    const r = Math.imul(rotl(Math.imul(b, 5) >>> 0, 7), 9) >>> 0, t = (b << 9) >>> 0;
    c ^= a; d ^= b; b ^= c; a ^= d; c ^= t; d = rotl(d >>> 0, 11);
    return r;
  };
  const uniform = () => ((next() >>> 5) * 67108864 + (next() >>> 6) + 0.5) / 9007199254740992;
  let spare = null;
  const normal = () => {                                 // Box-Muller
    if (spare !== null) { const x = spare; spare = null; return x; }
    const r = Math.sqrt(-2 * Math.log(uniform())), t = 2 * Math.PI * uniform();
    spare = r * Math.sin(t);
    return r * Math.cos(t);
  };
  return { uniform, normal };
}

/** Normal distribution function: series near zero, continued fraction in the tails. */
export function normalCdf(x) {
  const z = Math.abs(x), pdf = Math.exp((-z * z) / 2) / Math.sqrt(2 * Math.PI);
  let upper;
  if (z < 3) { let term = z, sum = z; for (let n = 1; n < 200 && term > 1e-17 * sum; n++) { term *= (z * z) / (2 * n + 1); sum += term; } upper = 0.5 - pdf * sum; }
  else { let f = 0; for (let n = 60; n > 0; n--) f = n / (z + f); upper = pdf / (z + f); }
  return x > 0 ? 1 - upper : upper;
}

/**
 * Chance that a price following geometric Brownian motion ends below, or ever touches, a barrier.
 * drift and vol are per year, start = 1, barrier < 1.
 */
export const analytic = Object.freeze({
  terminal: ({ drift, vol, years, barrier }) => normalCdf((Math.log(barrier) - (drift - vol ** 2 / 2) * years) / (vol * Math.sqrt(years))),
  touch({ drift, vol, years, barrier }) {
    const m = drift - vol ** 2 / 2, b = Math.log(barrier), s = vol * Math.sqrt(years);
    return normalCdf((b - m * years) / s) + Math.exp((2 * m * b) / vol ** 2) * normalCdf((b + m * years) / s);
  },
});

/** 95% Wilson interval. It stays sensible when hits are few or zero. */
export function wilson(hits, n, z = 1.959963984540054) {
  const p = hits / n, k = 1 + (z * z) / n, mid = (p + (z * z) / (2 * n)) / k, half = (z / k) * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n));
  return { low: Math.max(0, mid - half), high: Math.min(1, mid + half), half_width: half };
}

const BLOCK = 4096;
function hitsIn(kind, p, steps, seed, block, n) {
  const g = generator(seed, kind, block), dt = p.years / steps, m = (p.drift - p.vol ** 2 / 2) * dt, s = p.vol * Math.sqrt(dt), b = Math.log(p.barrier), v = p.vol ** 2 * dt;
  let hits = 0;
  for (let i = 0; i < n; i++) {
    let x = 0, out = false;
    for (let k = 0; k < steps && !out; k++) {
      const y = x + m + s * g.normal();
      /* The bridge term is the chance of touching the barrier between two steps. Without it the estimate is biased low. */
      if (kind === "touch") out = y <= b || g.uniform() < Math.exp((-2 * (x - b) * (y - b)) / v);
      x = y;
    }
    if (kind === "terminal" ? x <= b : out) hits++;
  }
  return hits;
}

/**
 * Doubles the path count until the interval is narrow enough. It has converged only if a second,
 * independently seeded run agrees too. It never reports convergence after reaching max_paths.
 */
export function simulate({ kind, params, seed, steps = kind === "touch" ? 16 : 1, tolerance, max_paths = 1 << 20, min_paths = 1 << 13 }) {
  if (!["terminal", "touch"].includes(kind) || !(params.barrier > 0 && params.barrier < 1) || !(params.vol > 0) || !(params.years > 0) || !(tolerance > 0)) fail("usage", "bad_stress");
  const run = (s, paths) => { let h = 0; for (let b = 0; b * BLOCK < paths; b++) h += hitsIn(kind, params, steps, s, b, Math.min(BLOCK, paths - b * BLOCK)); return h; };
  const history = [];
  let paths = min_paths, ci, hits;
  for (;; paths *= 2) {
    hits = run(seed, paths); ci = wilson(hits, paths);
    history.push({ paths, estimate: hits / paths, half_width: ci.half_width });
    if (ci.half_width <= tolerance || paths * 2 > max_paths) break;
  }
  const narrow = ci.half_width <= tolerance;
  const check = narrow ? wilson(run(`${seed}:check`, paths), paths) : null;
  const agree = check !== null && check.low <= ci.high && ci.low <= check.high;
  const exact = analytic[kind](params);
  return {
    kind, params, seed, steps, paths, estimate: hits / paths, ...ci, tolerance, converged: narrow && agree, reason: !narrow ? "path_limit" : agree ? "converged" : "seeds_disagree",
    analytic: exact, analytic_inside: exact >= ci.low && exact <= ci.high, history,
  };
}

/** Hill estimate of the tail index from the largest k losses. */
export function tailIndex(losses, k = Math.floor(Math.sqrt(losses.length))) {
  const top = losses.filter((x) => x > 0).sort((a, b) => b - a).slice(0, k + 1);
  if (top.length < k + 1 || k < 10) return null;
  return k / top.slice(0, k).reduce((n, x) => n + Math.log(x / top[k]), 0);
}
/**
 * Mean loss with an interval only when the tail allows one. With a tail index of 2 or less the variance
 * is infinite, so the usual interval is false precision.
 */
export function meanLoss(losses) {
  const n = losses.length, alpha = tailIndex(losses), mean = losses.reduce((a, b) => a + b, 0) / n;
  if (alpha === null || alpha <= 2.5) return { mean: null, half_width: null, tail_index: alpha, status: alpha === null ? "too_few_losses" : "unstable_tail" };
  const sd = Math.sqrt(losses.reduce((a, x) => a + (x - mean) ** 2, 0) / (n - 1));
  return { mean, half_width: (1.96 * sd) / Math.sqrt(n), tail_index: alpha, status: "ok" };
}
