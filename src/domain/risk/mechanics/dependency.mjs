// What a set of holdings depends on. A price feed, a bridge, an issuer or an
// admin key can hurt a holding without backing it, so exposure.mjs, which
// follows backing, does not see them. See METHODS["dependency-exposure"].
import { refusal } from "../../replay/lib/refuse.mjs";
import * as R from "../../replay/lib/rational.mjs";
import { compare } from "../../replay/lib/canonical.mjs";

export const KINDS = Object.freeze(["backing", "price", "bridge", "governance", "custody", "execution"]);
const need = (ok, code) => { if (!ok) throw new RangeError(code); };
/**
 * holdings: [{ id, asset, value }], links: [{ from, to, kind }]: `from` stops working as expected when `to` fails.
 * incomplete: names whose own dependencies are not fully known.
 * Each holding counts once for each thing it reaches, however many paths lead there. The amounts of
 * different things overlap, so they must not be added up.
 */
export function dependencyExposure(holdings, links, incomplete = []) {
  need(new Set(holdings.map((h) => h.id)).size === holdings.length, "holding_listed_twice"); const next = new Map(), known = new Set(holdings.map((h) => h.asset));
  for (const l of links) { need(KINDS.includes(l.kind), "unknown_kind"); need(typeof l.from === "string" && l.from && typeof l.to === "string" && l.to && l.from !== l.to, "bad_link"); known.add(l.from).add(l.to); (next.get(l.from) ?? next.set(l.from, []).get(l.from)).push(l); }
  for (const x of incomplete) if (!known.has(x)) throw refusal(RangeError, "not_in_the_graph", x); const open = new Set(incomplete), by = new Map(), unsure = []; let total = R.ZERO;
  for (const h of holdings) {
    const value = R.parse(h.value); need(value.n >= 0n, "negative_value"); total = R.add(total, value); const kinds = new Map(), queue = [h.asset], seen = new Set(queue);
    while (queue.length) { const x = queue.shift(); for (const l of next.get(x) ?? []) { (kinds.get(l.to) ?? kinds.set(l.to, new Set()).get(l.to)).add(l.kind); if (!seen.has(l.to)) { seen.add(l.to); queue.push(l.to); } } }
    if ([...seen].some((x) => open.has(x))) unsure.push({ id: h.id, value });
    for (const [name, k] of kinds) { if (name === h.asset) continue; const e = by.get(name) ?? by.set(name, { value: R.ZERO, holdings: [], kinds: new Set() }).get(name); e.value = R.add(e.value, value); e.holdings.push(h.id); for (const x of k) e.kinds.add(x); }
  }
  const share = (x) => (total.n === 0n ? null : R.toString(R.div(x, total)));
  const things = [...by].map(([name, e]) => { const more = R.sum(unsure.filter((u) => !e.holdings.includes(u.id)).map((u) => u.value)); return { name, value: R.toString(e.value), share: share(e.value), at_most: R.toString(R.add(e.value, more)), exact: more.n === 0n, holdings: e.holdings.sort(compare), kinds: [...e.kinds].sort(compare) }; });
  things.sort((x, y) => R.cmp(R.parse(y.value), R.parse(x.value)) || compare(x.name, y.name));
  // A thing nobody listed can stand behind every holding whose dependencies are not fully known.
  return { total: R.toString(total), things, shared: things.filter((t) => t.holdings.length > 1).map((t) => t.name), not_fully_known: { holdings: unsure.map((u) => u.id).sort(compare), value: R.toString(R.sum(unsure.map((u) => u.value))) } };
}
