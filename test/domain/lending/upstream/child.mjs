// Runs pinned website modules in their own process. It receives a temporary
// directory of verified files, reads jobs on stdin and writes results. The
// parent starts it with Node's permission model: no writes, no child
// processes, reads limited to that directory and this file.
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";
import { readFileSync } from "node:fs";

// The modules import one hash function from a package that is not installed here.
const shim = "data:text/javascript," + encodeURIComponent('import{createHash}from"node:crypto";export const sha256=(b)=>new Uint8Array(createHash("sha256").update(b).digest());');
registerHooks({ resolve: (s, c, next) => (s === "@noble/hashes/sha2.js" ? { url: shim, shortCircuit: true } : next(s, c)),
  load: (u, c, next) => (u.startsWith("file:") && u.endsWith(".js") ? { format: "module", source: readFileSync(new URL(u)), shortCircuit: true } : next(u, c)) });
const root = pathToFileURL(process.argv[2] + "/").href;
const load = (p) => import(root + p);
const [{ sealManifest, replay }, { positionMeasures }, fork, ingest, { createFakeObservationStore }] = await Promise.all(
  ["worker/lib/lending/aave-replay.js", "worker/lib/position-math.js", "worker/lib/chain/fork-recovery.js", "worker/lib/ingest-contract.js", "test/lib/fake-observation-store.mjs"].map(load));

const run = {
  aave: (manifest) => replay(sealManifest(manifest)).aggregates.accounts,
  position: (input) => positionMeasures(input),
  fork: ({ stored, incoming, source, finalized }) => { const by = new Map(source.map((h) => [h.number, h])); return fork.classifyFork({ stored, incoming, finalized, source: { header: (n) => by.get(n) ?? null } }); },
  async ingest({ deliveries }) {
    const store = createFakeObservationStore(), results = [];
    for (const d of deliveries) results.push((await ingest.applyBatch(store, d.items, { ...d.ctx, attempt_id: await ingest.attemptIdFor(d.page, d.items) })).status);
    return { results, rows: store.rows.map((r) => ({ subject: r.envelope.subject_id, value: r.envelope.value, revision: r.revision, state: r.state })) };
  },
};
let text = ""; for await (const c of process.stdin.setEncoding("utf8")) text += c;
const out = [];
for (const j of JSON.parse(text)) { try { out.push({ ok: await run[j.kind](j.input) }); } catch (e) { out.push({ error: String(e.message) }); } }
process.stdout.write(JSON.stringify(out));
