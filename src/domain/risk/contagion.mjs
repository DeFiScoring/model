// Clearing payments in a network of obligations (Eisenberg and Noe, 2001):
// limited liability, proportional sharing, no default costs.
//
// `clear` finds the greatest clearing vector exactly. `iterate` is the
// bounded version: it squeezes the answer between two sequences and says so
// when they have not met by the iteration limit.
import { refusal } from "../replay/lib/refuse.mjs";
import * as R from "../replay/lib/rational.mjs";
import { deepFreeze, digest } from "../replay/lib/canonical.mjs";

function parse({ nodes, assets, owes }) {
  const n = nodes.length, at = new Map(nodes.map((x, i) => [x, i]));
  if (at.size !== n) throw new RangeError("duplicate_node");
  const e = nodes.map((x) => { if (!Object.hasOwn(assets, x)) throw refusal(RangeError, "assets_unknown", x); const v = R.parse(assets[x]); if (v.n < 0n) throw new RangeError("negative_assets"); return v; });
  const L = nodes.map(() => nodes.map(() => R.ZERO)), seen = new Set();
  for (const o of owes) {
    const i = at.get(o.from), j = at.get(o.to), v = R.parse(o.amount); if (i === undefined || j === undefined || i === j || v.n < 0n) throw new RangeError("bad_obligation");
    if (seen.has(o.id)) throw refusal(RangeError, "obligation_counted_twice", o.id); seen.add(o.id); L[i][j] = R.add(L[i][j], v);
  }
  const due = L.map(R.sum), share = L.map((r, i) => r.map((x) => (due[i].n === 0n ? R.ZERO : R.div(x, due[i]))));
  return { n, e, L, due, share };
}
const inflow = (g, p, j) => R.sum(p.map((x, i) => R.mul(g.share[i][j], x)));

function solve(A, b) { // Gauss-Jordan over rationals
  const n = b.length, M = A.map((r, i) => [...r, b[i]]);
  for (let c = 0; c < n; c++) {
    const p = M.findIndex((r, i) => i >= c && r[c].n !== 0n); if (p < 0) return null; [M[c], M[p]] = [M[p], M[c]];
    const d = M[c][c]; M[c] = M[c].map((x) => R.div(x, d));
    for (let i = 0; i < n; i++) if (i !== c && M[i][c].n !== 0n) { const f = M[i][c]; M[i] = M[i].map((x, k) => R.sub(x, R.mul(f, M[c][k]))); }
  }
  return M.map((r) => r[n]);
}
/**
 * Every solution gives the same equity (Eisenberg and Noe, theorem 1), so two
 * solutions can differ only inside a closed ring: nodes with no equity that
 * owe only each other. Remove nodes until such a ring, or nothing, is left.
 */
function unique(g, p) {
  const ring = new Set(p.map((_, i) => i).filter((i) => p[i].n > 0n && R.eq(R.add(g.e[i], inflow(g, p, i)), p[i])));
  for (let again = true; again;) { again = false; for (const i of ring) if (g.L[i].some((v, j) => v.n > 0n && !ring.has(j))) { ring.delete(i); again = true; } }
  return ring.size === 0;
}
function report(input, g, p, extra) {
  const name = input.nodes, str = R.toString, wave = extra.wave ?? new Map(), bare = name.map((_, i) => R.lt(R.add(g.e[i], R.sum(g.L.map((r) => r[i]))), g.due[i]));
  return deepFreeze({ schema: "dsi-clearing/1", evidence_class: "deterministic_calculation", input_digest: digest(input), state: "cleared", unique: unique(g, p), payments: Object.fromEntries(name.map((x, i) => [x, str(p[i])])), equity: Object.fromEntries(name.map((x, i) => [x, str(R.sub(R.add(g.e[i], inflow(g, p, i)), p[i]))])),
    defaults: name.filter((_, i) => R.lt(p[i], g.due[i])).map((x) => { const i = name.indexOf(x); return { node: x, unpaid: str(R.sub(g.due[i], p[i])), cause: bare[i] ? "own_position" : "contagion", wave: wave.get(i) }; }), assumptions: ["no default costs", "creditors share in proportion to what they are owed", "one clearing date"] });
}

export function clear(input) {
  const g = parse(input), wave = new Map(); let p = [...g.due];
  for (let round = 1; round <= g.n + 1; round++) {
    const D = []; for (let i = 0; i < g.n; i++) if (R.lt(R.add(g.e[i], inflow(g, p, i)), g.due[i])) { if (!wave.has(i)) wave.set(i, round); D.push(i); }
    const known = [...wave.keys()].sort((a, b) => a - b);
    if (!D.some((i) => wave.get(i) === round)) return report(input, g, p, { wave });
    const A = known.map((i) => known.map((j) => R.sub(i === j ? R.ONE : R.ZERO, g.share[j][i]))), b = known.map((i) => R.add(g.e[i], R.sum(g.due.map((d, j) => (wave.has(j) ? R.ZERO : R.mul(g.share[j][i], d))))));
    const x = solve(A, b); if (!x) return deepFreeze({ state: "abstained", reason: "no_unique_solution" });
    p = [...g.due]; known.forEach((i, k) => { p[i] = x[k]; });
  }
  return deepFreeze({ state: "abstained", reason: "no_fixed_point_found" });
}

/** Monotone iteration from full payment (above) and from nothing (below), rounded outward to `digits`. */
export function iterate(input, { maxIterations, tolerance, digits = 30 }) {
  if (!Number.isSafeInteger(maxIterations) || maxIterations < 1) throw new TypeError("max_iterations_required");
  const g = parse(input), tol = R.parse(tolerance), scale = R.rat(10n ** BigInt(digits));
  const step = (p, up) => p.map((_, i) => { const x = R.min(g.due[i], R.add(g.e[i], inflow(g, p, i))), y = R.mul(x, scale); return R.min(g.due[i], R.div(R.rat(up ? R.ceil(y) : R.floor(y)), scale)); });
  let hi = [...g.due], lo = g.due.map(() => R.ZERO), n = 0, wide = R.max(R.ZERO, g.due.reduce(R.max, R.ZERO));
  while (n < maxIterations && R.lt(tol, wide)) { hi = step(hi, true); lo = step(lo, false); n++; wide = hi.map((x, i) => R.sub(x, lo[i])).reduce(R.max, R.ZERO); }
  return deepFreeze({ state: R.lt(tol, wide) ? "not_converged" : "bounded", iterations: n, widest: R.toString(wide), bounds: Object.fromEntries(input.nodes.map((x, i) => [x, { lower: R.toString(lo[i]), upper: R.toString(hi[i]) }])) });
}
