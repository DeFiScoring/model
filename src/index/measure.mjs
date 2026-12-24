// Compares an index with edges a person read from the source. Precision needs a complete scope, so each group
// names the part of the graph it lists in full, and every other edge in that scope counts as wrong.
import { compare } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { requireRevision } from "./query.mjs";

const node = (n, grain) => {
  if (n.route) return `${n.route.method ?? "*"} ${n.route.path}`;
  if (n.table) return n.table;
  return grain === "symbol" && n.symbol ? `${n.path}#${n.symbol}` : n.path;
};
const within = (list, n) => !list || list.includes(node(n, "symbol")) || (n.path !== undefined && list.includes(n.path));

function observed(index, g) {
  const s = g.select;
  const [a, b] = g.grain === "file-to-symbol" ? ["file", "symbol"] : [g.grain, g.grain];
  const found = new Set();
  for (const e of index.edges) {
    if (e.type !== g.type || !within(s.from, e.from) || !within(s.to, e.to)) continue;
    if (s.role && index.files[e.from.path].role !== s.role) continue;
    if (s.external && e.from.path === e.to.path) continue;
    // The route table itself also implements a route. A handler group asks for the function that serves it.
    if (s.handlers && !e.from.symbol) continue;
    found.add(`${node(e.from, a)} -> ${node(e.to, b)}`);
  }
  return found;
}

const rate = (n) => ({
  ...n,
  precision: n.matched + n.extra ? n.matched / (n.matched + n.extra) : null,
  recall: n.matched + n.missed ? n.matched / (n.matched + n.missed) : null,
});

/** Precision and recall per group, per slice and in total, with each wrong and missed edge named. */
export function measure(index, slices) {
  if (slices.schema !== "dsi.index-slices.v1") fail("usage", "bad_slices");
  if (index.repo !== slices.repo) fail("drift", "index_repository_mismatch");
  requireRevision(index, slices.commit);
  const total = { matched: 0, extra: 0, missed: 0 };
  const report = slices.slices.map((slice) => {
    const sum = { matched: 0, extra: 0, missed: 0 };
    const groups = slice.groups.map((g) => {
      const want = new Set(g.expected.map(([a, b]) => `${a} -> ${b}`));
      const got = observed(index, g);
      const extra = [...got].filter((k) => !want.has(k)).sort(compare);
      const missed = [...want].filter((k) => !got.has(k)).sort(compare);
      const n = { matched: want.size - missed.length, extra: extra.length, missed: missed.length };
      for (const k of Object.keys(sum)) { sum[k] += n[k]; total[k] += n[k]; }
      return { name: g.name, type: g.type, ...rate(n), extra_edges: extra, missed_edges: missed };
    });
    return { name: slice.name, ...rate(sum), groups };
  });
  return { commit: index.commit, slices: report, total: rate(total) };
}
