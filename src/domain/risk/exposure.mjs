// Shared exposure. Wrapped assets are looked through to what finally backs
// them, and one unit of backing is counted once however many claims rest on it.
import * as R from "../replay/lib/rational.mjs";
import { compare } from "../replay/lib/canonical.mjs";

const total = (m) => [...m.values()].reduce(R.add, R.ZERO);
const show = (m) => Object.fromEntries([...m].sort(([a], [b]) => compare(a, b)).map(([k, v]) => [k, R.toString(v)]));
const bump = (m, k, v) => m.set(k, R.add(m.get(k) ?? R.ZERO, v));

/**
 * holdings: [{ holder, asset, value }], wraps: { asset: [{ underlying, share }] }.
 * Shares may sum to less than one: the rest is `unresolved`. A cycle or shares
 * above one are errors in the evidence and are refused.
 */
export function lookThrough(holdings, wraps = {}) {
  const memo = new Map();
  const resolve = (asset, path) => {
    if (path.includes(asset)) throw new RangeError(`backing_cycle:${[...path, asset].join(">")}`);
    if (memo.has(asset)) return memo.get(asset);
    const out = new Map(); let backed = R.ZERO;
    if (!Object.hasOwn(wraps, asset)) out.set(asset, R.ONE);
    else {
      for (const w of wraps[asset]) { const s = R.parse(w.share); if (s.n < 0n) throw new RangeError("negative_share"); backed = R.add(backed, s); for (const [u, v] of resolve(w.underlying, [...path, asset])) bump(out, u, R.mul(s, v)); }
      if (R.lt(R.ONE, backed)) throw new RangeError(`shares_above_one:${asset}`);
      if (R.lt(backed, R.ONE)) bump(out, `unresolved:${asset}`, R.sub(R.ONE, backed));
    }
    memo.set(asset, out); return out;
  };
  const by = new Map(), holders = new Map();
  for (const h of holdings) for (const [u, s] of resolve(h.asset, [])) { const v = R.mul(R.parse(h.value), s); bump(by, u, v); (holders.get(u) ?? holders.set(u, new Set()).get(u)).add(h.holder); }
  return { by_underlying: show(by), total: R.toString(total(by)), shared: [...holders].filter(([, s]) => s.size > 1).map(([u, s]) => ({ underlying: u, holders: [...s].sort(compare) })).sort((a, b) => compare(a.underlying, b.underlying)) };
}

/** claims: [{ claimant, pool, value }] on backing pools: { pool: value }. Reused backing is reported, not added. */
export function reuse(claims, backing) {
  const by = new Map(); for (const c of claims) bump(by, c.pool, R.parse(c.value));
  return [...by].sort(([a], [b]) => compare(a, b)).map(([pool, claimed]) => { const b = Object.hasOwn(backing, pool) ? R.parse(backing[pool]) : null; return { pool, claimed: R.toString(claimed), backing: b && R.toString(b), counted: b && R.toString(R.min(claimed, b)), claims_per_unit: b && b.n > 0n ? R.toString(R.div(claimed, b)) : null, state: !b ? "backing_unknown" : R.lt(b, claimed) ? "over_claimed" : "covered" }; });
}

/** Who fails together when one price source fails. Sources with one upstream form one group. */
export function commonOracle(exposures, sources) {
  const groups = new Map();
  for (const e of exposures) { const s = sources[e.source_id], g = s?.upstream_group ?? `unknown:${e.source_id}`, x = groups.get(g) ?? groups.set(g, { value: R.ZERO, holders: new Set(), sources: new Set() }).get(g); x.value = R.add(x.value, R.parse(e.value)); x.holders.add(e.holder); x.sources.add(e.source_id); }
  const all = [...groups.values()].reduce((a, g) => R.add(a, g.value), R.ZERO);
  return [...groups].sort(([a], [b]) => compare(a, b)).map(([group, g]) => ({ group, independence_known: !group.startsWith("unknown:"), value: R.toString(g.value), share: all.n > 0n ? R.toString(R.div(g.value, all)) : null, holders: [...g.holders].sort(compare), sources: [...g.sources].sort(compare) }));
}

/** Herfindahl index. An unattributed remainder gives bounds: spread infinitely thin, or all with the largest holder. */
export function concentration(values, { unattributed = "0" } = {}) {
  const xs = values.map(R.parse), u = R.parse(unattributed), all = R.add(R.sum(xs), u);
  if ([...xs, u].some((x) => x.n < 0n)) throw new RangeError("negative_value");
  if (all.n === 0n) return { state: "abstained", reason: "nothing_held" };
  const sq = (x) => R.mul(x, x), base = R.sum(xs.map(sq)), top = xs.length ? xs.reduce(R.max) : R.ZERO, of = (x) => R.toString(R.div(x, sq(all)));
  const upper = R.add(R.sub(base, sq(top)), sq(R.add(top, u)));
  return { state: "estimated", unit: "sum of squared shares", lower: of(base), upper: of(upper), exact: u.n === 0n };
}
