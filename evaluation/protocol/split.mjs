// Assigns candidate cases to development or heldout BEFORE any retrieval index
// is built. Cases that resemble each other, or share a family, root cause or
// lineage, form one component and always move together; a component that spans
// the time cutoff is excluded rather than cut in two.
import { features, resemblance, scan } from "./contamination.mjs";
import { compare, utcMs } from "../../src/validation/kernel/canonical.mjs";

export function components(cases) {
  const parent = cases.map((_, i) => i), find = (i) => { while (parent[i] !== i) i = parent[i] = parent[parent[i]]; return i; };
  const f = cases.map(features);
  for (let i = 0; i < cases.length; i++) for (let j = i + 1; j < cases.length; j++) if (find(i) !== find(j) && resemblance(f[i], f[j]).length) parent[find(i)] = find(j);
  const by = new Map();
  cases.forEach((c, i) => { const r = find(i); by.set(r, [...(by.get(r) ?? []), c]); });
  return [...by.values()].map((g) => g.sort((a, b) => compare(a.id, b.id))).sort((a, b) => compare(a[0].id, b[0].id));
}

/** Everything after `cutoff` is heldout, everything at or before it development. */
export function assignSplits(cases, { cutoff }) {
  const t = utcMs(cutoff);
  if (t === null) throw new TypeError("cutoff must be a UTC timestamp");
  for (const c of cases) if (!["id", "family", "root_cause", "lineage", "text"].every((k) => typeof c?.[k] === "string" && c[k])) throw new TypeError(`case ${c?.id} is incomplete`);
  const out = {};
  for (const g of components(cases)) {
    const times = g.map((c) => utcMs(c.as_of));
    const split = times.some((x) => x === null) ? "excluded" : times.every((x) => x > t) ? "heldout" : times.every((x) => x <= t) ? "development" : "excluded";
    for (const c of g) out[c.id] = split;
  }
  const kept = cases.filter((c) => out[c.id] !== "excluded").map((c) => ({ ...c, split: out[c.id] }));
  return { assignment: out, scan: scan({ cases: kept }) };
}
