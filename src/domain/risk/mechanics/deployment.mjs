// Which calculation applies to one contract at one block. It reads a dossier
// view from asOf() (issue #19) and never guesses: no claim, a disputed claim or
// a mere hypothesis gives a refusal.
import { compare } from "../../replay/lib/canonical.mjs";

const SOLID = new Set(["observation", "deterministic_calculation"]);
/** calculations: { "protocol_id@release": id }. */
export function identify(view, contract, calculations) {
  if (view?.schema !== "dsi.dossier-view.v1") throw new TypeError("dossier_view_required");
  const base = { protocol_id: view.protocol_id, network: view.network, market: view.market, contract, block: view.block, known_at: view.known_at, synthetic: view.synthetic }, no = (reason, claim_ids = []) => ({ ...base, state: "refused", reason, claim_ids });
  const entity = view.entities.find((e) => e.id === contract); if (!entity) return no("contract_unknown");
  if (entity.network !== view.network) return no("other_network");
  const pick = (subject, predicate) => { const all = view.claims.filter((c) => c.subject === subject && c.predicate === predicate), ids = all.map((c) => c.id).sort(compare); if (!all.length) return { no: no(`${predicate}_unknown`) }; if (all.some((c) => c.disputed)) return { no: no(`${predicate}_disputed`, ids) }; if (!all.every((c) => SOLID.has(c.weakest_class))) return { no: no(`${predicate}_not_observed`, ids) }; return { claim: all[0], ids }; };
  const impl = pick(contract, "implemented_by"); if (impl.no) return impl.no;
  const release = pick(impl.claim.object.entity, "release"); if (release.no) return release.no;
  const key = `${view.protocol_id}@${release.claim.object.value}`; if (!Object.hasOwn(calculations, key)) return no("no_calculation_for_release", release.ids);
  return {
    ...base, state: "identified", calculation: calculations[key], implementation: impl.claim.object.entity, release: release.claim.object.value, address: entity.address, claim_ids: [...impl.ids, ...release.ids].sort(compare),
    // The calculation holds from the later start to the earlier end of both claims. Announced changes are listed, not applied.
    valid: { from_block: Math.max(impl.claim.effective.from_block, release.claim.effective.from_block), to_block: [impl.claim.effective.to_block, release.claim.effective.to_block].filter((x) => x !== null).reduce((a, b) => (a === null || b < a ? b : a), null) }, scheduled: view.scheduled,
    code_hash: "not_recorded", // a dossier names an implementation and has no field for its code hash
  };
}
