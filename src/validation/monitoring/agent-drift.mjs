// Watches a running model system for change since it was evaluated. One part
// compares identities, where any difference counts. The other compares rates
// over two windows of observations, where chance has to be ruled out.
//
// It reports a change and what it may invalidate. It names no cause, and quiet
// is not proof: see `detectable`, the smallest worsening that a window would
// have shown.
import { compare, digest, isDigest, seal } from "../kernel/canonical.mjs";
import { wilson } from "../kernel/stats.mjs";

/** Exact parts of the evaluated system. A part without a digest cannot be watched. */
export const IDENTITIES = Object.freeze(["model", "corpus", "policy", "runtime", "methodology", "evaluation"]);
export function identityDrift(evaluated, serving) {
  const events = [];
  for (const k of IDENTITIES) { const a = evaluated?.[k], b = serving?.[k]; if (!isDigest(a) || !isDigest(b)) events.push({ kind: "identity", part: k, change: "unknown" }); else if (a !== b) events.push({ kind: "identity", part: k, change: "changed", from: a, to: b }); }
  return events;
}

/** direction: which way is worse. margin: the smallest change worth an alert. of: rows that count, or null for all. */
export const RATES = Object.freeze({
  provider_failure: { of: null, bad: (r) => r.provider_ok === false, seen: (r) => typeof r.provider_ok === "boolean", margin: 0.02 },
  citation_broken: { of: (r) => r.answered === true, bad: (r) => r.citations_ok === false, seen: (r) => typeof r.citations_ok === "boolean", margin: 0.02 },
  refusal: { of: (r) => r.provider_ok === true, bad: (r) => r.answered === false, seen: (r) => typeof r.answered === "boolean", margin: 0.05 },
  unsupported_answer: { of: (r) => r.answered === true, bad: (r) => r.supported === false, seen: (r) => typeof r.supported === "boolean", margin: 0.02 },
});
export const AMOUNTS = Object.freeze({ latency_ms: 0.25, peak_bytes: 0.2, tokens: 0.25, cost_usd: 0.25 });

const logFact = (() => { const t = [0]; return (n) => { while (t.length <= n) t.push(t.at(-1) + Math.log(t.length)); return t[n]; }; })();
const choose = (n, k) => logFact(n) - logFact(k) - logFact(n - k);
/** Fisher's exact test, one-sided: the chance of at least this many bad rows in the new window if nothing changed. */
export function fisherWorse(b0, n0, b1, n1) {
  const K = b0 + b1, N = n0 + n1; let p = 0;
  for (let x = b1; x <= Math.min(K, n1); x++) if (K - x <= n0) p += Math.exp(choose(n1, x) + choose(n0, K - x) - choose(N, K));
  return Math.min(1, p);
}
/** One-sided rank test with tie correction and normal approximation: is the new window larger? */
export function rankWorse(a, b) {
  const all = [...a.map((v) => [v, 0]), ...b.map((v) => [v, 1])].sort((x, y) => x[0] - y[0]), n = all.length; let R = 0, ties = 0;
  for (let i = 0; i < n;) { let j = i; while (j < n && all[j][0] === all[i][0]) j++; const rank = (i + 1 + j) / 2, t = j - i; ties += t ** 3 - t; for (let k = i; k < j; k++) if (all[k][1]) R += rank; i = j; }
  const n0 = a.length, n1 = b.length, U = R - (n1 * (n1 + 1)) / 2, v = ((n0 * n1) / 12) * (n + 1 - ties / (n * (n - 1))); if (!(v > 0)) return 1;
  return upperTail((U - (n0 * n1) / 2 - 0.5) / Math.sqrt(v));
}
/** Upper tail of the standard normal (Abramowitz and Stegun 26.2.17, error below 7.5e-8). */
function upperTail(z) { if (z < 0) return 1 - upperTail(-z); const t = 1 / (1 + 0.2316419 * z), d = Math.exp((-z * z) / 2) / Math.sqrt(2 * Math.PI); return d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429)))); }
/** Chi-square upper tail by Wilson-Hilferty. */
const chiTail = (x, k) => (x <= 0 ? 1 : upperTail(((x / k) ** (1 / 3) - (1 - 2 / (9 * k))) / Math.sqrt(2 / (9 * k))));
/** Did the mix of task kinds change? Kinds with too few rows to test are joined into one group. */
export function mixChange(a, b) {
  const kinds = [...new Set([...a, ...b])].sort(compare), n0 = a.length, n1 = b.length, cells = []; let rest = [0, 0];
  for (const k of kinds) { const c = [a.filter((x) => x === k).length, b.filter((x) => x === k).length]; if (((c[0] + c[1]) * Math.min(n0, n1)) / (n0 + n1) < 5) rest = [rest[0] + c[0], rest[1] + c[1]]; else cells.push(c); }
  if (rest[0] + rest[1]) cells.push(rest);
  const N = n0 + n1, stat = cells.reduce((s, [x, y]) => { const e0 = ((x + y) * n0) / N, e1 = ((x + y) * n1) / N; return s + (x - e0) ** 2 / e0 + (y - e1) ** 2 / e1; }, 0), distance = kinds.reduce((s, k) => s + Math.abs(a.filter((x) => x === k).length / n0 - b.filter((x) => x === k).length / n1), 0) / 2;
  return { p: cells.length > 1 ? chiTail(stat, cells.length - 1) : 1, distance, new_kinds: kinds.filter((k) => !a.includes(k)) };
}

const median = (xs) => { const s = [...xs].sort((a, b) => a - b), n = s.length; return (s[(n - 1) >> 1] + s[n >> 1]) / 2; }, r4 = (x) => Number(x.toFixed(4));
/** The smallest true rate in the new window that would very likely alert, by the same test. */
function detectable(b0, n0, n1, alpha, margin) { for (let k = 0; k <= n1; k++) if (k / n1 - b0 / n0 >= margin && fisherWorse(b0, n0, k, n1) <= alpha) { let p = k / n1; while (p < 1 && wilson(Math.round(p * n1), n1)[0] < (k - 0.5) / n1) p += 0.005; return r4(Math.min(1, p)); } return null; }

/**
 * reference and recent: rows { kind, provider_ok, answered, supported, citations_ok, latency_ms, peak_bytes, tokens, cost_usd }.
 * A value that was not observed is null and is counted, never read as good. alpha is the false-alarm chance of one whole
 * check; it is shared over all tests. An alert also needs a change of at least the margin.
 */
export function agentDrift({ evaluated, serving, reference, recent, alpha = 0.01, min_rows = 50, max_unseen = 0.05 }) {
  if (!(alpha > 0 && alpha < 1) || !Number.isSafeInteger(min_rows) || min_rows < 20) throw new TypeError("options");
  const events = identityDrift(evaluated, serving), tests = [], each = alpha / (Object.keys(RATES).length + Object.keys(AMOUNTS).length + 1);
  const put = (name, t) => { tests.push({ name, ...t }); if (["worse", "changed", "not_observed", "new_kind"].includes(t.status)) events.push({ kind: "behaviour", part: name, change: t.status }); };
  for (const [name, d] of Object.entries(RATES)) {
    const use = (rows) => rows.filter((r) => d.of === null || d.of(r)), a = use(reference), b = use(recent), A = a.filter(d.seen), B = b.filter(d.seen);
    if (b.length && 1 - B.length / b.length > max_unseen) { put(name, { status: "not_observed", rows: [a.length, b.length] }); continue; }
    if (A.length < min_rows || B.length < min_rows) { put(name, { status: "too_few_rows", rows: [A.length, B.length] }); continue; }
    const b0 = A.filter(d.bad).length, b1 = B.filter(d.bad).length, p = fisherWorse(b0, A.length, b1, B.length), diff = b1 / B.length - b0 / A.length;
    put(name, { status: p <= each && diff >= d.margin ? "worse" : "no_change_shown", rows: [A.length, B.length], rate: [r4(b0 / A.length), r4(b1 / B.length)], p: Number(p.toPrecision(3)), detectable: detectable(b0, A.length, B.length, each, d.margin) });
  }
  for (const [name, margin] of Object.entries(AMOUNTS)) {
    const get = (rows) => rows.map((r) => r[name]).filter((v) => Number.isFinite(v) && v >= 0), A = get(reference), B = get(recent);
    if (A.length >= min_rows && recent.length && 1 - B.length / recent.length > max_unseen) { put(name, { status: "not_observed", rows: [A.length, B.length] }); continue; }
    if (A.length < min_rows || B.length < min_rows) { put(name, { status: "too_few_rows", rows: [A.length, B.length] }); continue; }
    const p = rankWorse(A, B), m = [median(A), median(B)]; put(name, { status: p <= each && m[1] > m[0] * (1 + margin) ? "worse" : "no_change_shown", rows: [A.length, B.length], median: m.map(r4), p: Number(p.toPrecision(3)) });
  }
  if (reference.length < min_rows || recent.length < min_rows) put("task_mix", { status: "too_few_rows", rows: [reference.length, recent.length] });
  else { const m = mixChange(reference.map((r) => r.kind), recent.map((r) => r.kind)); put("task_mix", { status: m.new_kinds.length ? "new_kind" : m.p <= each && m.distance >= 0.1 ? "changed" : "no_change_shown", rows: [reference.length, recent.length], p: Number(m.p.toPrecision(3)), distance: r4(m.distance), new_kinds: m.new_kinds }); }
  const identity = events.some((e) => e.kind === "identity"), behaviour = events.some((e) => e.kind === "behaviour"), blind = tests.some((t) => t.status === "too_few_rows");
  return seal({ schema: "dsi.agent-drift/1", status: identity ? "requalify" : behaviour ? "investigate" : blind ? "not_enough_data" : "no_change_shown", events, tests, alpha, windows: [digest(reference), digest(recent)] });
}
