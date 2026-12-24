// Checks the network evidence record and renders it as a table.
//
//   node evaluation/network-coverage/evidence.mjs > docs/network-coverage/network-evidence.md
//
// The record is research. It holds no combined score and cannot activate a source.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { fail } from "../../src/lib/errors.mjs";
import { RIGHTS } from "./snapshot.mjs";

export const RECORD = JSON.parse(readFileSync(new URL("./networks.v1.json", import.meta.url), "utf8"));
const LEVELS = ["high", "medium", "low", "none"], DATE = /^\d{4}(-\d{2}){0,2}$/;
const TOP = ["schema", "as_of", "purpose", "activates_source", "combined_score", "core", "dimensions", "sources", "networks", "research_order"];
const need = (ok, code) => { if (!ok) fail("usage", code); };
const keys = (o, want, code) => need(o !== null && typeof o === "object" && Object.keys(o).sort().join() === [...want].sort().join(), code);

export function checkEvidence(r) {
  keys(r, TOP, "bad_record"); need(r.schema === "dsi.network-evidence/1" && r.purpose === "research", "bad_record");
  need(r.activates_source === false, "record_cannot_activate"); need(r.combined_score === null, "no_combined_score");
  for (const s of Object.values(r.sources)) { keys(s, ["url", "stated", "read", "rights"], "bad_source"); need(/^https:\/\//.test(s.url) && (s.stated === null || (DATE.test(s.stated) && s.stated <= s.read)) && DATE.test(s.read) && s.read <= r.as_of && RIGHTS.includes(s.rights), "bad_source"); }
  const used = new Set(Object.values(r.networks).flatMap((n) => Object.values(n).flatMap((e) => e.sources)));
  need(Object.keys(r.sources).every((s) => used.has(s)), "unused_source");
  for (const [name, dims] of Object.entries(r.networks)) for (const [d, e] of Object.entries(dims)) {
    keys(e, ["finding", "confidence", "sources", "limitation"], "bad_evidence");
    need(r.dimensions.includes(d) && LEVELS.includes(e.confidence) && e.limitation && e.sources.every((s) => Object.hasOwn(r.sources, s)), "bad_evidence");
    need((e.finding === null) === (e.confidence === "none") && (e.finding === null) === (e.sources.length === 0), "claim_needs_source");
    // Amounts from sources that restrict reuse stay out of this public file.
    if (e.sources.some((s) => r.sources[s].rights === "restricted")) need(!/[$€]|\d+(\.\d+)?\s?(%|billion|million|bn\b)/i.test(e.finding + e.limitation), "restricted_figure");
    need(name.length > 0, "bad_evidence");
  }
  for (const n of r.core) need(Object.hasOwn(r.networks, n) && r.dimensions.every((d) => Object.hasOwn(r.networks[n], d)), "core_network_incomplete");
  for (const q of r.research_order) {
    keys(q, ["question", "basis", "order", "next", "reason", "evidence", "confidence", "as_of", "rights"], "bad_recommendation");
    need(DATE.test(q.as_of) && LEVELS.slice(0, 3).includes(q.confidence) && q.rights && q.evidence.length, "bad_recommendation");
    for (const n of q.order) need(q.evidence.some((p) => p.startsWith(`${n}/`)), "recommendation_without_evidence");
    // A recommendation is never surer than its weakest evidence.
    for (const p of q.evidence) { const [n, d] = p.split("/"), e = r.networks[n]?.[d]; need(e?.finding && LEVELS.indexOf(q.confidence) >= LEVELS.indexOf(e.confidence), "recommendation_overstated"); }
  }
  return r;
}

export function render(r) {
  const words = (s) => { const t = s.replaceAll("_", " "); return t[0].toUpperCase() + t.slice(1); }, out = [];
  out.push("# Network evidence", "", `Rendered from [\`networks.v1.json\`](../../evaluation/network-coverage/networks.v1.json). State of ${r.as_of}. Do not edit by hand.`, "",
    "This is research. It has no combined score, admits no network and activates no source. Figures from sources that restrict republication are left out.", "",
    "Confidence: **high** means that the project's own text was read, or a cited file was checked. **Medium** means a search summary of the page or a secondary record. **None** means no evidence.", "", "## Research order, one question at a time", "", "| Question | Basis | Order | Next | Confidence | Reason |", "|---|---|---|---|---|---|");
  for (const q of r.research_order) out.push(`| ${q.question} | ${q.basis} | ${q.order.join(", ")} | ${q.next ?? "none"} | ${q.confidence} | ${q.reason} |`);
  out.push("", "The orders answer different questions and must not be merged into one ranking.");
  for (const d of r.dimensions) {
    out.push("", `## ${words(d)}`, "", "| Network | Finding | Confidence | Sources | Limitation |", "|---|---|---|---|---|");
    for (const [n, dims] of Object.entries(r.networks)) { const e = dims[d]; if (e) out.push(`| ${n} | ${e.finding ?? "No evidence"} | ${e.confidence} | ${e.sources.map((s) => `[${s}](${r.sources[s].url})`).join(", ") || "none"} | ${e.limitation} |`); }
    const open = Object.keys(r.networks).filter((n) => !r.networks[n][d]); if (open.length) out.push("", `Not examined: ${open.join(", ")}.`);
  }
  out.push("", "## Sources", "", "| Source | Date stated | Date read | Rights |", "|---|---|---|---|", ...Object.entries(r.sources).map(([k, s]) => `| [${k}](${s.url}) | ${s.stated ?? "undated"} | ${s.read} | ${s.rights} |`), "");
  return out.join("\n");
}
if (process.argv[1] === fileURLToPath(import.meta.url)) process.stdout.write(render(checkEvidence(RECORD)));
