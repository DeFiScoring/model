// Shared exposure. Wrapped assets are looked through to what finally backs
// them, and one unit of backing is counted once however many claims rest on it.
import { refusal } from "../replay/lib/refuse.mjs";
import * as R from "../replay/lib/rational.mjs";
import { compare } from "../replay/lib/canonical.mjs";

const total = (m) => [...m.values()].reduce(R.add, R.ZERO);
const show = (m) => Object.fromEntries([...m].sort(([a], [b]) => compare(a, b)).map(([k, v]) => [k, R.toString(v)]));
const bump = (m, k, v) => m.set(k, R.add(m.get(k) ?? R.ZERO, v));

/**
 * holdings: [{ holder, asset, value, backs? }], wraps: { asset: [{ underlying, share }] }.
 * `backs` names the wrapped asset that a holding is the reserve of. Claims on
 * that wrapper already count this reserve, so only the part above the recorded
 * claims is added. A reserve that is not marked cannot be recognised.
 * Shares may sum to less than one: the rest is `unresolved`. A cycle or shares
 * above one are errors in the evidence and are refused.
 */
export function lookThrough(holdings, wraps = {}) {
  const height = new Map(), net = new Map(), gross = new Map(), flow = new Map(), holders = new Map();
  const visit = (asset, path) => { // checks the wrapping graph and gives each wrapper its height
    if (path.includes(asset)) throw refusal(RangeError, "backing_cycle", [...path, asset]);
    if (height.has(asset) || !Object.hasOwn(wraps, asset)) return height.get(asset) ?? 0;
    let h = 0, backed = R.ZERO;
    for (const w of wraps[asset]) { const s = R.parse(w.share); if (s.n < 0n) throw new RangeError("negative_share"); backed = R.add(backed, s); h = Math.max(h, visit(w.underlying, [...path, asset])); }
    if (R.lt(R.ONE, backed)) throw refusal(RangeError, "shares_above_one", asset);
    height.set(asset, h + 1); return h + 1;
  };
  const add = (into, asset, v, holder, track) => {
    if (!Object.hasOwn(wraps, asset)) { bump(into, asset, v); if (holder !== null) (holders.get(asset) ?? holders.set(asset, new Set()).get(asset)).add(holder); return; }
    if (track) bump(flow, asset, v);
    let left = v; for (const w of wraps[asset]) { const part = R.mul(v, R.parse(w.share)); left = R.sub(left, part); add(into, w.underlying, part, holder, track); }
    if (left.n > 0n) add(into, `unresolved:${asset}`, left, holder, track);
  };
  const hs = holdings.map((h) => { const value = R.parse(h.value); if (value.n < 0n) throw new RangeError("negative_value"); visit(h.asset, []); if (h.backs !== undefined) { if (!Object.hasOwn(wraps, h.backs) || !wraps[h.backs].some((w) => w.underlying === h.asset)) throw refusal(RangeError, "not_a_reserve_of", h.backs); visit(h.backs, []); } return { ...h, value }; });
  for (const h of hs) { add(gross, h.asset, h.value, h.holder, false); if (h.backs === undefined) add(net, h.asset, h.value, null, true); }
  const reserves = new Map(); // several holdings can back the same leg of a wrapper
  for (const h of hs) if (h.backs !== undefined) { const k = JSON.stringify([h.backs, h.asset]); reserves.set(k, { backs: h.backs, asset: h.asset, value: R.add(reserves.get(k)?.value ?? R.ZERO, h.value) }); }
  for (const r of [...reserves.values()].sort((a, b) => height.get(b.backs) - height.get(a.backs))) { // outer wrappers first: their excess is a claim on inner ones
    const share = R.sum(wraps[r.backs].filter((w) => w.underlying === r.asset).map((w) => R.parse(w.share))), extra = R.sub(r.value, R.mul(flow.get(r.backs) ?? R.ZERO, share));
    if (extra.n > 0n) add(net, r.asset, extra, null, true);
  }
  return { by_underlying: show(net), total: R.toString(total(net)), sum_of_claims: R.toString(total(gross)), counted_twice: R.toString(R.sub(total(gross), total(net))), shared: [...holders].filter(([, s]) => s.size > 1).map(([u, s]) => ({ underlying: u, holders: [...s].sort(compare) })).sort((a, b) => compare(a.underlying, b.underlying)) };
}

/** claims: [{ claimant, pool, value }] on backing pools: { pool: value }. Reused backing is reported, not added. */
export function reuse(claims, backing) {
  const by = new Map(); for (const c of claims) bump(by, c.pool, R.parse(c.value));
  return [...by].sort(([a], [b]) => compare(a, b)).map(([pool, claimed]) => { const b = Object.hasOwn(backing, pool) ? R.parse(backing[pool]) : null; return { pool, claimed: R.toString(claimed), backing: b && R.toString(b), counted: b && R.toString(R.min(claimed, b)), claims_per_unit: b && b.n > 0n ? R.toString(R.div(claimed, b)) : null, state: !b ? "backing_unknown" : R.lt(b, claimed) ? "over_claimed" : "covered" }; });
}

/**
 * Who fails together when one price source fails. Sources with one upstream
 * form one group, and a position counts once per group. A position that relies
 * on two groups is in both, so shares can sum to more than one.
 */
export function commonOracle(exposures, sources) {
  const groups = new Map();
  const positions = new Map();
  for (const e of exposures) { if (typeof e.position_id !== "string" || !e.position_id) throw new TypeError("position_id_required"); if (positions.has(e.position_id) && positions.get(e.position_id) !== e.value) throw new RangeError("position_value_conflict"); positions.set(e.position_id, e.value); }
  for (const e of exposures) { const s = sources[e.source_id], g = s?.upstream_group ?? `unknown:${e.source_id}`, x = groups.get(g) ?? groups.set(g, { value: R.ZERO, seen: new Set(), holders: new Set(), sources: new Set() }).get(g); if (!x.seen.has(e.position_id)) x.value = R.add(x.value, R.parse(e.value)); x.seen.add(e.position_id); x.holders.add(e.holder); x.sources.add(e.source_id); }
  const all = R.sum([...positions.values()].map(R.parse));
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
