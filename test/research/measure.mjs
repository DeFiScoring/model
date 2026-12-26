// Time at a fixed and at doubled size for #7, #8, #19, #27 and #30, with synthetic data. #12 has its own: dsi retrieval scale.
//   node --import ./test/support/no-network.mjs test/research/measure.mjs
// It proves no limit. It gives a later run on the same machine something to compare with.
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { asOfGraph } from "../../src/domain/protocols/graph-view.mjs";
import { scaledGraph } from "../../src/domain/protocols/graph-synthetic.mjs";
import { importExport, listCandidates } from "../../src/intake/importer.mjs";
import { parseMember } from "../../src/intake/parsers/index.mjs";
import { openStore } from "../../src/intake/store.mjs";
import { readZip } from "../../src/intake/zip.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { createImpactMap } from "../../src/knowledge/release/impact.mjs";
import { digest, pretty } from "../../src/lib/canonical.mjs";
import { experienceSubject } from "../../src/memory/admission.mjs";
import { openMemory } from "../../src/memory/store.mjs";
import { diffSnapshots } from "../../src/research/snapshot.mjs";
import { makeExport, tmpStore } from "../intake/support/export.mjs";
import { makeXlsx } from "../intake/support/zip.mjs";
import { channel, USE } from "../knowledge/support/release.mjs";
import { samples } from "../support/samples.mjs";

const round = (x) => Number(x.toFixed(1)), timed = (fn) => { const t = performance.now(); const value = fn(); return { ms: performance.now() - t, value }; };
const median = (fn, runs) => round(Array.from({ length: runs }, () => timed(fn).ms).sort((a, b) => a - b)[runs >> 1]);

function intake(t, files) {
  const text = (i) => `# Note ${i}\n\n${Array.from({ length: 200 }, (_, j) => `Sentence ${j} of note ${i} talks about synthetic limits.`).join("\n\n")}`;
  // Every tenth file is a workbook, which is much larger once it is unpacked.
  const book = (i) => makeXlsx([{ title: "Limits", rows: Array.from({ length: 200 }, (_, r) => [`limit ${i}.${r}`, "synthetic note about one limit", r]) }]);
  const members = Array.from({ length: files }, (_, i) => (i % 10 ? { path: `n${i}.md`, data: text(i) } : { path: `n${i}.xlsx`, data: book(i), tabs: { Limits: { disposition: "import" } } })), x = makeExport(members), store = openStore(path.join(tmpStore(t), "research"));
  const stored = x.manifest.members.reduce((n, m) => n + m.bytes, 0), expanded = members.reduce((n, m) => n + (m.path.endsWith(".xlsx") ? readZip(m.data).reduce((k, e) => k + e.size, 0) : m.data.length), 0);
  const { ms } = timed(() => importExport({ store, parse: (m) => ({ ok: true, result: parseMember(m) }), ...x })), passages = listCandidates(store);
  return { files, stored_mb: round(stored / 1e6), expanded_mb: round(expanded / 1e6), passages: passages.length, import_ms: round(ms), expanded_mb_per_s: round(expanded / 1e3 / ms), input: digest(x.manifest), output: digest(passages.map((p) => p.passage_digest)) };
}
function release(t, records, runs) {
  const x = channel(t), { store, records: rs } = x.ready(Array.from({ length: records }, (_, i) => ({ path: `f${i}.md`, data: `Synthetic passage number ${i} about limits.` }))), view_ms = median(() => store.view(USE), runs);
  const notice = x.notice({ records: [{ record_id: rs[0].record_id, reason_code: "incorrect" }] }), applied = timed(() => store.applyNotice(notice)), after = timed(() => store.view(USE));
  return { records, view_ms, notice_ms: round(applied.ms), next_view_ms: round(after.ms), still_served: after.value.passages.filter((p) => p.id === rs[0].record_id).length, input: digest(rs.map((r) => r.data.passage_digest)), output: digest(after.value.passages.map((p) => p.digest)) };
}
function graph(copies, runs) { const g = scaledGraph(copies), ask = { at: "2026-01-20T00:00:00Z", known_at: "2026-01-20T00:00:00Z" }; return { relations: g.relations.length, view_ms: median(() => asOfGraph(g, ask), runs), input: digest(g), output: digest(asOfGraph(g, ask).relations.map((r) => r.id)) }; }
function memory(t, entries, runs) {
  const base = tmpStore(t), m = openMemory({ simulated: true, attempts: path.join(base, "a"), verified: path.join(base, "v"), watermarks: path.join(base, "w"), impact: createImpactMap(), revocations: () => ({ sequence: 1, withdrawn: [] }), exclusion: exclusionList({ version: "none" }), now: () => Date.parse("2026-01-10T00:00:00Z") });
  const given = [];
  for (let i = 0; i < entries; i++) {
    const experience = { schema: "dsi.experience.v1", id: `exp.n${i}`, kind: "decision", task_id: `task.n${i}`, repo: "example/synthetic", proposed_by: { id: "actor.model" }, scope: ["src/a.mjs"], counterevidence: ["None found."], valid_from: "2026-01-03T00:00:00Z", review_expires_at: "2027-01-01T00:00:00Z", supersedes: null, parents: [], body: { statement: "A statement.", rationale: "A reason.", rejected_options: [], citations: [samples.citation] } };
    given.push(digest(experience));
    m.admit({ experience, receipts: [], at: "2026-01-10T00:00:00Z", decision: { ...structuredClone(samples.decision), subject: { kind: "evidence", digest: digest(experienceSubject(experience, [])) }, decided_at: "2026-01-05T00:00:00Z", expires_at: "2027-01-01T00:00:00Z" } });
  }
  const ask = (o) => m.lookup({ as_of: "2026-02-01T00:00:00Z", ...o }), replay = { task_id: "task.n0", base_sha: "0".repeat(40) };
  return { entries, lookup_ms: median(() => ask(), runs), replay_ms: median(() => ask({ replay }), runs), left_out: entries - ask({ replay }).hits.length, input: digest(given), output: digest(ask({ replay }).hits.map((h) => h.id)) };
}
function research(sources, runs) {
  const src = (i, version) => ({ id: `s${i}`, record_id: `doc.s${i}`, protocol_id: "example", title: `Title ${i}`, url: null, first_party: true, upstream_group: `group-${i}`, version, digest: digest(`${i} ${version}`), published_at: null, retrieved_at: "2026-01-02T00:00:00Z", last_verified_at: null, rights: { status: "cleared", expires_at: null }, facts: [{ subject: `p${i}`, name: "fee", value: Number(version) }] });
  const snap = (day, changed) => ({ schema: "dsi.source-snapshot.v1", id: `snapshot.d${day}`, taken_at: `2026-01-0${day}T00:00:00Z`, sources: Array.from({ length: sources }, (_, i) => src(i, i < changed ? "2" : "1")) }), a = snap(3, 0), b = snap(4, sources / 100), ms = median(() => diffSnapshots(a, b), runs);
  return { sources, changed: sources / 100, diff_ms: ms, ms_per_1000: round((ms * 1000) / sources), input: digest([a, b]), output: digest(diffSnapshots(a, b)) };
}

/** size: 1 is the documented size. Every part runs at this size and at twice this size. */
export function measure({ size = 1, runs = 9 } = {}) {
  const after = [], t = { after: (fn) => after.push(fn) }, twice = (n, fn) => [1, 2].map((k) => fn(Math.max(1, Math.round(n * size)) * k));
  try {
    return {
      schema: "dsi.research-measure.v1", node: process.version, cpu: os.cpus()[0]?.model ?? null, runs,
      intake: twice(100, (n) => intake(t, n)), release: twice(200, (n) => release(t, n, runs)), graph: twice(50, (n) => graph(n, runs)), memory: twice(200, (n) => memory(t, n, runs)), research: twice(1000, (n) => research(n, runs)),
    };
  } finally { for (const fn of after) fn(); }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) process.stdout.write(pretty(measure()));
