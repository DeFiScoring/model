// Runs pinned website modules for compare.mjs. The limits are in ../upstream/launch.mjs.
import { createHash } from "node:crypto";
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";

// The lending module needs one hash function from a package that is not installed here.
globalThis.__sha256 = (b) => new Uint8Array(createHash("sha256").update(b).digest());
registerHooks({ resolve: (s, c, next) => (s === "@noble/hashes/sha2.js" ? { url: "data:text/javascript,export const sha256=globalThis.__sha256", shortCircuit: true } : next(s, c)),
  load: (u, c, next) => next(u, u.startsWith("file:") ? { ...c, format: "module" } : c) });
const at = (p) => import(`${pathToFileURL(process.argv[2]).href}/${p}`);
const [lending, position, fork, ingest, { createFakeObservationStore }] = await Promise.all(["worker/lib/lending/aave-replay.js", "worker/lib/position-math.js", "worker/lib/chain/fork-recovery.js", "worker/lib/ingest-contract.js", "test/lib/fake-observation-store.mjs"].map(at));

const run = {
  lending: (m) => lending.replay(lending.sealManifest(m)).aggregates.accounts.a,
  position: (x) => position.positionMeasures(x),
  fork: ({ source, ...x }) => { const by = new Map(source.map((h) => [h.number, h])); return fork.classifyFork({ ...x, source: { header: (n) => by.get(n) ?? null } }); },
  async ingest({ envelope, deliveries }) {
    const store = createFakeObservationStore();
    for (const [i, d] of deliveries.entries()) await ingest.applyBatch(store, [{ envelope: { ...envelope, value: d.value } }], { run_id: "r", attempt_id: `a${i}`, ingested_at: d.ingested_at });
    const latest = await ingest.latestOf(store, ingest.seriesKey(envelope));
    return { latest: latest.envelope.value, latest_ingested_at: latest.ingested_at, revisions: store.rows.length };
  },
};
let text = "";
for await (const c of process.stdin.setEncoding("utf8")) text += c;
const out = [];
for (const [kind, input] of JSON.parse(text)) { try { out.push({ ok: await run[kind](input) }); } catch (e) { out.push({ error: String(e.message).slice(0, 200) }); } }
process.stdout.write(JSON.stringify(out));
