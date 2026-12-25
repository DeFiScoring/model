// Do several providers describe the same chain? Hashes are compared, never
// heights alone, and nothing is decided by majority: two brands can resell one
// upstream, and a wrong majority is still wrong.
import { compare } from "../replay/lib/canonical.mjs";
import { network } from "./profiles.mjs";

const pos = (n) => Number.isSafeInteger(n) && n >= 0;
const need = (ok, why) => { if (!ok) throw new TypeError(why); };

/**
 * reports: [{ provider, upstream, network, head: { position, hash }, finalized: { position, hash } | null, headers: [{ position, hash }] }]
 * verdict, worst first:
 *   finalized_conflict  a finalized hash is contradicted. Stop and ask a person.
 *   equivocation        one provider gives two hashes for one position
 *   fork                two hashes above finality. Wait or rewind.
 *   insufficient        fewer independent upstreams than required cover the same positions
 *   lagging             the same chain, and some providers are behind
 *   agree
 */
export function compareProviders(reports, { network: id, minIndependent }) {
  need(network(id).replay !== "unsupported", "unsupported_network"); need(Number.isSafeInteger(minIndependent) && minIndependent >= 2, "at_least_two_independent_upstreams");
  need(new Set(reports.map((r) => r.provider)).size === reports.length, "provider_listed_twice");
  const seen = new Map(), equivocation = new Set(); // position -> hash -> Set(provider)
  const group = new Map(), final = new Map();
  for (const r of reports) {
    need(typeof r.provider === "string" && r.provider, "provider_required"); need(r.network === id, "wrong_chain"); need(pos(r.head?.position) && r.head.hash, "head_required");
    // An undeclared upstream is not evidence of independence: all of them count as one group.
    group.set(r.provider, r.upstream || "undeclared");
    for (const h of [...r.headers, r.head, ...(r.finalized ? [r.finalized] : [])]) {
      need(pos(h.position) && typeof h.hash === "string" && h.hash, "header_required");
      const at = seen.get(h.position) ?? seen.set(h.position, new Map()).get(h.position);
      if ([...at].some(([hash, who]) => hash !== h.hash && who.has(r.provider))) equivocation.add(r.provider);
      (at.get(h.hash) ?? at.set(h.hash, new Set()).get(h.hash)).add(r.provider);
    }
    if (r.finalized) final.set(r.provider, r.finalized);
  }
  const groups = (who) => new Set([...who].map((p) => group.get(p)));
  const positions = [...seen].sort(([a], [b]) => a - b);
  const conflicts = positions.filter(([, at]) => at.size > 1).map(([position, at]) => ({ position, finalized_by: [...final].filter(([p, f]) => f.position >= position && [...at].some(([, who]) => who.has(p))).map(([p]) => p).sort(compare), claims: [...at].map(([hash, who]) => ({ hash, providers: [...who].sort(compare), upstreams: groups(who).size })).sort((a, b) => compare(a.hash, b.hash)) }));
  // The highest position below every conflict that enough independent upstreams confirm with one hash.
  const limit = conflicts[0]?.position ?? Infinity, shared = positions.filter(([p, at]) => p < limit && groups([...at.values()][0]).size >= minIndependent).at(-1);
  const heads = reports.map((r) => r.head.position), top = Math.max(0, ...heads), behind = reports.filter((r) => r.head.position < top).map((r) => ({ provider: r.provider, by: top - r.head.position })).sort((a, b) => compare(a.provider, b.provider));
  const verdict = conflicts.some((c) => c.finalized_by.length) ? "finalized_conflict" : equivocation.size ? "equivocation" : conflicts.length ? "fork" : !shared ? "insufficient" : behind.length ? "lagging" : "agree";
  return { network: id, verdict, agreed_to: shared ? { position: shared[0], hash: [...shared[1].keys()][0], upstreams: groups([...shared[1].values()][0]).size } : null, independent_upstreams: new Set(group.values()).size, conflicts, equivocating: [...equivocation].sort(compare), behind };
}
