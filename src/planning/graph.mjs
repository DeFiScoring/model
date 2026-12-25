// Dependency graph functions shared by reconciliation and scheduling. Nodes are { id, deps: [id] }.
import { compare } from "../lib/canonical.mjs";

/** Issue numbers sort as numbers, also when they are strings. */
export const order = (a, b) => (/^\d{1,15}$/.test(a) && /^\d{1,15}$/.test(b) ? Number(a) - Number(b) : compare(String(a), String(b)));

/** Groups of nodes that depend on each other, and nodes that depend on themselves. Iterative Tarjan. */
export function cycles(nodes) {
  const deps = new Map(nodes.map((n) => [n.id, [...n.deps].sort(order)])), num = new Map(), low = new Map(), on = new Set(), stack = [], out = [];
  let count = 0;
  for (const root of [...deps.keys()].sort(order)) {
    if (num.has(root)) continue;
    const work = [[root, 0]];
    while (work.length) {
      const top = work.at(-1), [v] = top;
      if (top[1] === 0) { num.set(v, count); low.set(v, count++); stack.push(v); on.add(v); }
      const next = deps.get(v)[top[1]++];
      if (next !== undefined) {
        if (!deps.has(next)) continue;
        if (!num.has(next)) work.push([next, 0]); else if (on.has(next)) low.set(v, Math.min(low.get(v), num.get(next)));
        continue;
      }
      work.pop();
      if (work.length) low.set(work.at(-1)[0], Math.min(low.get(work.at(-1)[0]), low.get(v)));
      if (low.get(v) === num.get(v)) {
        const group = []; let w;
        do { w = stack.pop(); on.delete(w); group.push(w); } while (w !== v);
        if (group.length > 1 || deps.get(v).includes(v)) out.push(group.sort(order));
      }
    }
  }
  return out.sort((a, b) => order(a[0], b[0]));
}

/** One fixed order in which every node follows its dependencies. Nodes in or behind a cycle are returned apart. */
export function topological(nodes) {
  const ids = new Set(nodes.map((n) => n.id)), left = new Map(nodes.map((n) => [n.id, new Set(n.deps.filter((d) => ids.has(d)))])), users = new Map(nodes.map((n) => [n.id, []]));
  for (const n of nodes) for (const d of left.get(n.id)) users.get(d).push(n.id);
  const sorted = [];
  let ready = [...left].filter(([, d]) => !d.size).map(([id]) => id).sort(order);
  while (ready.length) {
    const next = [];
    for (const id of ready) { sorted.push(id); for (const u of users.get(id)) { left.get(u).delete(id); if (!left.get(u).size) next.push(u); } }
    ready = next.sort(order);
  }
  const done = new Set(sorted);
  return { order: sorted, stuck: [...ids].filter((id) => !done.has(id)).sort(order) };
}
