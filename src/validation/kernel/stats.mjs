// Interval estimates and paired comparisons used by the gates and the runner.
import { rng } from "./prng.mjs";
import { Q } from "./rational.mjs";

export const Z95 = 1.959964; // same constant as the website's intel.qualification.v1

const validCount = (k, n) => Number.isSafeInteger(k) && Number.isSafeInteger(n) && n > 0 && k >= 0 && k <= n;

/** Wilson score interval, or null when there is no usable denominator. */
export function wilson(k, n, z = Z95) {
  if (!validCount(k, n)) return null;
  const p = k / n, z2 = z * z, d = 1 + z2 / n;
  const c = (p + z2 / (2 * n)) / d, h = (z * Math.sqrt((p * (1 - p)) / n + z2 / (4 * n * n))) / d;
  return [k === 0 ? 0 : Math.max(0, c - h), k === n ? 1 : Math.min(1, c + h)];
}
/** Smallest n at which a flawless run has a Wilson lower bound >= target. Null when unreachable (target >= 1). */
export function flawlessN(target, z = Z95) {
  if (!(target > 0 && target < 1)) return target <= 0 ? 1 : null;
  let n = Math.max(1, Math.floor((z * z * target) / (1 - target)) - 1);
  while (wilson(n, n, z)[0] < target) n++;
  return n;
}

/** Exact two-sided sign test on discordant pairs. */
export function signTest(better, worse) {
  if (![better, worse].every((x) => Number.isSafeInteger(x) && x >= 0)) throw new TypeError("sign test needs counts");
  const n = better + worse;
  if (n === 0) return 1;
  let s = 0n, term = 1n;
  for (let i = 0; i <= Math.min(better, worse); i++) { s += term; term = (term * BigInt(n - i)) / BigInt(i + 1); }
  const p = new Q(2n * s, 1n << BigInt(n));
  return p.gt(1) ? 1 : p.toNumber();
}

export function quantile(sorted, p) {
  if (!sorted.length) return null;
  return sorted[Math.min(sorted.length, Math.max(1, Math.ceil(p * sorted.length))) - 1]; // nearest rank
}

/**
 * Percentile bootstrap of a mean, resampling whole families. Sibling cases
 * share a root cause, so treating them as independent understates the width.
 * rows: [{ family, value }]. Fewer than `min_families` clusters give null.
 */
export function clusterBootstrapMean(rows, { seed, reps = 2000, level = 0.95, min_families = 10 }) {
  if (seed === undefined) throw new TypeError("bootstrap needs a seed");
  if (!Number.isSafeInteger(reps) || reps < 100 || !(level > 0 && level < 1) || !Number.isSafeInteger(min_families) || min_families < 2) throw new TypeError("invalid bootstrap options");
  if (rows.some((r) => typeof r?.family !== "string" || !r.family || !Number.isFinite(r.value))) throw new TypeError("bootstrap rows need a family and a finite value");
  const by = new Map();
  for (const r of rows) { const c = by.get(r.family) ?? { s: 0, n: 0 }; c.s += r.value; c.n += 1; by.set(r.family, c); }
  const clusters = [...by.keys()].sort().map((k) => by.get(k));
  const n = rows.length;
  const mean = n ? clusters.reduce((a, c) => a + c.s, 0) / n : null;
  if (clusters.length < min_families) return { mean, ci: null, families: clusters.length, n, reason: "too_few_families" };
  const g = rng(`bootstrap:${seed}`), out = [];
  for (let b = 0; b < reps; b++) {
    let s = 0, m = 0;
    for (let i = 0; i < clusters.length; i++) { const c = clusters[g.int(0, clusters.length - 1)]; s += c.s; m += c.n; }
    out.push(s / m);
  }
  out.sort((a, b) => a - b);
  const a = (1 - level) / 2;
  return { mean, ci: [quantile(out, a), quantile(out, 1 - a)], families: clusters.length, n, reason: null };
}
