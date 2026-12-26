// Evidence for `dsi ask` from the retrieval module (#12), which searches the code index (#9) and released research (#8).
// The retriever is passed in. This module depends on its interface only:
//   search({ query, revision, release, as_of, k }) -> { status, code?, release, passages, degraded }
//   resolve(citation, { as_of }) -> { ok, text }
import { assertContract } from "../contracts/index.mjs";
import { digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { citationProblem, heldOutPath } from "./evidence.mjs";

const TOOL = Object.freeze({ id: "tool.retrieval", role: "documentation-evidence-editor", kind: "tool" });
/** The class that a reviewer gave the record. A missing or unknown class is restricted, so a gap never widens access. */
const CLASS = new Map([["public", "public"], ["programme-internal", "internal"]]);
const classOf = (access) => CLASS.get(access) ?? "restricted";
// The model cannot be trusted to treat an old finding as history, so it never sees one.
const HISTORY = ["rejected", "superseded"];

/** One string names one signed release, so an answer and its receipt pin the exact research that was read. */
export const releaseId = (r) => `${r.generation}:${r.manifest_sha256}`;
function parseRelease(id) {
  if (id === "none") return null;
  const m = /^(\d{1,15}):([0-9a-f]{64})$/.exec(id) ?? fail("usage", "bad_release", "use none or GENERATION:MANIFEST_SHA256");
  return { generation: Number(m[1]), manifest_sha256: m[2] };
}

export function createRetrievalEvidence({ retriever, clone, now, limit = 6 }) {
  return {
    /** Code is read again from Git. A document is resolved again, so a passage withdrawn after the search is refused. */
    verify(citation, text, { as_of } = {}) {
      if (citation.kind === "git") return citationProblem(clone, citation, text);
      const r = retriever.resolve(citation, { as_of: as_of ?? now });
      return !r.ok ? "citation_not_released" : r.text === text ? null : "text_differs_from_source";
    },
    async search({ question, revision, release, as_of }) {
      const pinned = parseRelease(release);
      const r = await retriever.search({ query: question, revision, release: pinned, as_of: as_of ?? now, k: limit });
      const gaps = new Set((r.degraded ?? []).map((d) => `retrieval_degraded_${d.replace(/[^a-z0-9]+/gi, "_")}`));
      const none = (gap) => ({ items: [], gaps: [...gaps, gap].sort() });
      if (r.status !== "ok") return none(`retrieval_${r.code}`);
      // The retriever accepts a query without a release. An answer must not: it would hide which research was read.
      if (digest(r.release ?? null) !== digest(pinned)) return none("release_not_pinned");

      const kept = [];
      for (const p of r.passages) {
        if (p.source.kind === "git" && heldOutPath(p.source.path)) gaps.add("evaluation_material_left_out");
        else if (HISTORY.includes(p.state)) gaps.add(`${p.state}_finding_left_out`);
        else if (p.injection_suspect) gaps.add("suspicious_passage_left_out");
        // Shown alone, one side of a dispute would look settled.
        else if (p.disputed && p.other_side === "not_available") gaps.add("disputed_finding_left_out");
        else kept.push({ p, id: `evidence.${digest(p.source).slice(0, 16)}` });
      }
      // The same holds when the other side was left out above.
      const alone = (p) => p.disputed && !kept.some((x) => x.p.claim === p.claim && x.p.stance !== p.stance);
      const drop = kept.filter(({ p }) => alone(p));
      for (const x of drop) { kept.splice(kept.indexOf(x), 1); gaps.add("disputed_finding_left_out"); }
      // Some passages support an answer only together with another one, which may have been left out above.
      const supports = (p) => p.supported && (!p.support_needs || kept.some((x) => p.support_needs.includes(x.p.id)));
      if (!kept.some(({ p }) => supports(p))) return none("retrieval_insufficient_evidence");
      // Nobody checked who approved this record. Only the synthetic channel releases such records.
      if (kept.some(({ p }) => p.source.kind !== "git" && p.decision_checked !== true)) gaps.add("research_approval_not_checked");
      const items = kept.map(({ p, id }) => {
        const code = p.source.kind === "git";
        return {
          evidence: assertContract("evidence", {
            schema: "dsi.evidence.v1", id, kind: code ? "source-code" : "research", trust: code ? "deterministic" : p.decision_checked === true ? "reviewed" : "unreviewed", admission: "admitted", classification: code ? "public" : classOf(p.access_class),
            summary: code ? "Source lines at a pinned commit." : "A passage of a signed research release.", content_digest: sha256(p.text), citations: [p.source], produced_by: TOOL, produced_at: now, parents: [],
          }),
          text: p.text, proposal: p.kind === "proposal" ? { ref: "research-proposal" } : null,
          conflicts_with: p.claim ? kept.filter((x) => x.p.claim === p.claim && x.p.stance !== p.stance).map((x) => x.id) : [],
        };
      });
      return { items, gaps: [...gaps].sort() };
    },
  };
}
