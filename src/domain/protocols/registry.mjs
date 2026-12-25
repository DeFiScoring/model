// Finds dossiers by exact deployment, answers for one deployment or abstains, and reports invalidation.
import { compare } from "../../lib/canonical.mjs";
import { fail } from "../../intake/kit.mjs";
import { asOf } from "./asof.mjs";
import { checkDossier } from "./dossier.mjs";

const abstain = (code, extra = {}) => ({ status: "abstained", code, ...extra });
const DEPENDENCY = { priced_by: "oracle", reads_from: "oracle", governed_by: "governance", administered_by: "access_control", bridged_through: "bridge", traded_on: "liquidity", links_library: "library" };

/** Sources of a claim and of everything it was derived from. */
function rootsOf(d, id) { const seen = new Set([id]), out = new Set(); for (const x of seen) { const c = d.claims.find((y) => y.id === x); c.source_ids.forEach((s) => out.add(s)); c.derived_from.forEach((p) => seen.add(p)); } return out; }
export function createRegistry(dossiers) {
  const all = dossiers.map(checkDossier), byKey = new Map();
  for (const d of all) { const k = `${d.protocol_id} ${d.network} ${d.market}`; if (byKey.has(k)) fail("duplicate_dossier"); byKey.set(k, d); }

  return {
    /** A name is not an identity. It gives the candidates known at this time, and the caller has to choose by ID. */
    findByLabel: (text, when, options) => all.flatMap((d) => asOf(d, when, options).entities.filter((e) => e.label.toLowerCase() === text.toLowerCase()).map((e) => ({ dossier_id: d.dossier_id, entity_id: e.id, network: e.network, address: e.address }))),

    view({ protocol_id, network, market }, when, options) {
      const d = byKey.get(`${protocol_id} ${network} ${market}`);
      if (!d) return abstain("unsupported_deployment");
      if (d.support.status === "unsupported") return abstain("unsupported_deployment", { reason: d.support.reason });
      const view = asOf(d, when, options);
      return view.claims.length ? { status: "ok", view } : abstain("no_evidence_at_this_time");
    },

    /** One contract in the shape that #20 to #24 read. A conflict or a missing fact is never filled in. */
    deployment(key, entity_id, when, options) {
      const r = this.view(key, when, options);
      if (r.status !== "ok") return r;
      const { view } = r, e = view.entities.find((x) => x.id === entity_id);
      if (!e) return abstain("unknown_entity");
      if (e.network !== view.network) return abstain("entity_on_other_network", { network: e.network });
      const guess = (c) => c.weakest_class === "hypothesis" || !c.independent_groups.length, of = (subject, predicate) => view.claims.filter((c) => c.subject === subject && c.predicate === predicate && !guess(c)), impl = of(entity_id, "implemented_by");
      const guesses = view.hypothetical_edges.filter((x) => x.from === entity_id && x.predicate === "implemented_by");
      if (guesses.length && !impl.length) return abstain("implementation_without_evidence", { claim_ids: guesses.map((x) => x.claim_id) });
      if (impl.some((c) => !["observation", "deterministic_calculation"].includes(c.weakest_class))) return abstain("implementation_not_observed", { claim_ids: impl.map((c) => c.id) });
      if (new Set(impl.map((c) => c.object.entity)).size > 1) return abstain("conflicting_implementation", { claim_ids: impl.map((c) => c.id) });
      // A claim in a circle was dropped. It may name another implementation, so the rest cannot answer alone.
      const circular = view.excluded.filter((x) => x.reason === "circular").map((x) => byKey.get(`${view.protocol_id} ${view.network} ${key.market}`).claims.find((c) => c.id === x.claim_id)).filter((c) => c.subject === entity_id && c.predicate === "implemented_by");
      if (circular.length) return abstain("implementation_in_circle", { claim_ids: circular.map((c) => c.id) });
      const release = impl.length ? of(impl[0].object.entity, "release") : [], settings = impl.length ? of(impl[0].object.entity, "parameter").filter((c) => c.object.name === "compiler_settings_digest") : [];
      return {
        status: "ok", protocol_id: view.protocol_id, network: view.network, entity_id, address: "value" in e.address ? e.address.value : { unknown: e.address.unknown ?? "synthetic dossier" },
        implementation: impl.length ? { id: impl[0].object.entity, source_revision: release.length === 1 ? release[0].object.value : { unknown: release.length ? "conflicting releases" : "no release claim" }, compiler_settings_digest: settings.length === 1 ? settings[0].object.value : { unknown: "no settings claim" }, effective: impl[0].effective, claim_id: impl[0].id, claim_ids: impl.map((c) => c.id) } : { unknown: "no implementation claim" },
        dependencies: view.edges.filter((x) => x.from === entity_id && DEPENDENCY[x.predicate]).map((x) => { const c = view.claims.find((y) => y.id === x.claim_id), v = of(x.to, "release"); return { kind: DEPENDENCY[x.predicate], target_id: x.to, version: v.length === 1 ? v[0].object.value : { unknown: "no release claim" }, effective: c.effective, claim_id: c.id, evidence_class: c.weakest_class, ...(c.disputed ? { disputed: true } : {}) }; }),
        hypotheses: view.hypothetical_edges.filter((x) => x.from === entity_id).map((x) => x.claim_id), conflicts: view.conflicts, support: view.support,
      };
    },

    /**
     * Claims that lose their basis, with one event per claim for #20 to #24.
     * change: { source_ids?, record_ids?, claim_ids?, cause, effective_at, known_at }.
     */
    invalidate({ source_ids = [], record_ids = [], claim_ids = [], cause, effective_at, known_at }) {
      const src = new Set(source_ids), rec = new Set(record_ids), hit = new Map();
      for (const d of all) {
        const lost = new Set(d.sources.filter((s) => src.has(s.id) || rec.has(s.record_id)).map((s) => s.id)), dead = new Set(d.claims.filter((c) => claim_ids.includes(c.id) || (c.source_ids.length && c.source_ids.every((s) => lost.has(s)))).map((c) => c.id));
        for (let grew = true; grew;) { grew = false; for (const c of d.claims) if (!dead.has(c.id) && c.derived_from.some((p) => dead.has(p))) { dead.add(c.id); grew = true; } }
        for (const c of dead) { const x = hit.get(c) ?? { dossiers: [], sources: new Set() }; x.dossiers.push(d.dossier_id); for (const s of rootsOf(d, c)) if (lost.has(s)) x.sources.add(s); hit.set(c, x); }
      }
      return [...hit].sort((a, b) => compare(a[0], b[0])).map(([claim_id, x]) => ({ claim_id, cause, effective_at, known_at, affected_dossier_ids: x.dossiers, source_ids: [...x.sources].sort(compare) }));
    },

    /** Links every dossier to the knowledge records behind it, so that a revocation reaches it. */
    register(impact) {
      for (const d of all) { const parents = [...new Set(d.sources.map((s) => s.record_id).filter(Boolean))]; if (parents.length) impact.register({ id: `dossier:${d.dossier_id}`, kind: "dossier", parents }); }
    },
  };
}
