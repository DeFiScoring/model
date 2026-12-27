// Runs pinned website modules for the verification of single functions.
import { registerHooks } from "node:module";
import { answer, type Handler, load, provideHash, type Untyped } from "./jobs.mts";

provideHash();
registerHooks({
  resolve: (name, context, next) =>
    name === "@noble/hashes/sha2.js"
      ? { url: "data:text/javascript,export const sha256=globalThis.__sha256", shortCircuit: true }
      : next(name, context),
  load: (url, context, next) => next(url, url.startsWith("file:") ? { ...context, format: "module" } : context),
});
const [lending, position, fork, ingest, fake] = await Promise.all([
  load("worker/lib/lending/aave-replay.js"),
  load("worker/lib/position-math.js"),
  load("worker/lib/chain/fork-recovery.js"),
  load("worker/lib/ingest-contract.js"),
  load("test/lib/fake-observation-store.mjs"),
]);

await answer(
  new Map<string, Handler>([
    ["lending", (manifest: Untyped) => lending.replay(lending.sealManifest(manifest)).aggregates.accounts.a],
    ["position", (input: Untyped) => position.positionMeasures(input)],
    [
      "fork",
      ({ source, ...input }: Untyped) => {
        const byNumber = new Map((source as { number: number }[]).map((header) => [header.number, header]));
        return fork.classifyFork({ ...input, source: { header: (number: number) => byNumber.get(number) ?? null } });
      },
    ],
    [
      "ingest",
      async ({ envelope, deliveries }: Untyped) => {
        const store = fake.createFakeObservationStore();
        for (const [i, d] of deliveries.entries()) {
          const run = { run_id: "r", attempt_id: `a${i}`, ingested_at: d.ingested_at };
          await ingest.applyBatch(store, [{ envelope: { ...envelope, value: d.value } }], run);
        }
        const latest = await ingest.latestOf(store, ingest.seriesKey(envelope));
        return { latest: latest.envelope.value, latest_ingested_at: latest.ingested_at, revisions: store.rows.length };
      },
    ],
  ]),
);
