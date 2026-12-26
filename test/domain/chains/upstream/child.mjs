// Runs the website's own adapter checks over our replay, in a limited process.
// The first argument is a temporary directory with the two verified files.
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";
import { ReplayError, createReplay, restoreReplay } from "../../../../src/domain/chains/replay.mjs";
import { chainSource } from "../../../../src/domain/chains/source.mjs";
import { NETS, story } from "../tapes.mjs";

const root = pathToFileURL(process.argv[2] + "/").href;
registerHooks({ load: (u, c, next) => (u.startsWith(root) ? { format: "module", source: readFileSync(new URL(u)), shortCircuit: true } : next(u, c)) });
const { runConformance } = await import(`${root}test/chain-conformance.mjs`), { defineAdapter, ChainError } = await import(`${root}worker/lib/chain/interface.js`);

let ids = 0;
/** The website's wrapper checks each request and each answer. Our refusals become its errors, and any other error stays visible as `unavailable`. */
const adapter = (replay, s) => defineAdapter({ id: "dsi:replay", clock: () => 0, attemptId: () => `att_${++ids}`, operations: Object.fromEntries(Object.entries(chainSource(replay, s)).map(([op, f]) => [op, async (r) => { try { return await f(r); } catch (e) { throw e instanceof ReplayError ? new ChainError(e.code, e.detail) : e; } }])) });
const out = [], fresh = (s) => createReplay({ network: s.network, start: s.start, maxRewind: 10 }), code = (r) => (r.ok ? "ok" : `${r.error.code}:${r.error.detail}`);

for (const name of Object.keys(NETS)) {
  const s = story(name), P = s.at, halted = s.conflict && fresh(s); if (halted) { [...s.first, ...s.conflict].forEach(halted.apply); }
  const conform = async (stage, r, tip, branch) => {
    const n = Number(tip.slice(1)), fixture = { network: { networkId: s.network, genesisHash: s.genesis }, head: { number: P(n), hash: tip }, ...(s.work ? {} : { finalized: { number: P(2), hash: "a2" } }), block: { number: P(4), hash: `${branch}4`, parentHash: "a3" }, logs: { fromBlock: P(1), toBlock: P(n), count: 2 * n } };
    out.push({ network: name, stage, kit: (await runConformance({ name, adapter: adapter(r, s), fixture, failing: halted ? adapter(halted, s) : null })).map((x) => ({ name: x.name, ok: x.ok })) });
  };
  const ask = async (stage, r, questions) => { const a = adapter(r, s), answers = {}; for (const [label, op, request] of questions) answers[label] = code(await a[op](request)); out.push({ network: name, stage, answers }); };
  const latest = ["head", "getHead", { tag: "latest" }], logs = (to) => ["logs", "getLogs", { fromBlock: P(1), toBlock: P(to) }];
  const r = fresh(s); s.first.forEach(r.apply); await conform("before the fork", r, "a5", "a");
  s.fork.forEach(r.apply); await conform("after the fork", r, "b6", "b");
  await ask("orphans", r, [["a4 by hash", "getBlock", { blockHash: "a4" }], ["a5 by hash", "getBlock", { blockHash: "a5" }], ["b4 by hash", "getBlock", { blockHash: "b4" }], ["finalized", "getHead", { tag: "finalized" }], ...(s.slots ? [["skipped slot", "getBlock", { block: P(3) + 1 }]] : [])]);
  const saved = r.checkpoint(), again = () => restoreReplay(structuredClone(saved), { expected: saved.digest, network: s.network });
  await conform("after a restart", again(), "b6", "b");
  // Work decides the head on Bitcoin, and a block without its parent has no known work, so its head stays where it was.
  const h = again(); s.missing_header.forEach(h.apply); await ask("missing header", h, [latest, logs(6), ["block behind the hole", "getBlock", { blockHash: "b8" }], logs(8).with(0, "logs over the hole")]); s.filled_header.forEach(h.apply); await conform("header filled", h, "b8", "b");
  const l = again(); s.missing_logs.forEach(l.apply); await ask("missing logs", l, [latest, logs(6), logs(8).with(0, "logs over the hole")]); s.filled_logs.forEach(l.apply); await conform("logs filled", l, "b8", "b");
  if (halted) await ask("finalized conflict", halted, [latest, logs(1), ["finalized", "getHead", { tag: "finalized" }], ["a1", "getBlock", { blockHash: "a1" }]]);
}
process.stdout.write(JSON.stringify(out));
