// Time and size at one and two times the work, for the parts that the workload
// check does not time. Numbers depend on the machine. The shape does not.
//
//   node --expose-gc test/domain/replay/performance.mjs [--size N]
import { parseArgs } from "node:util";
import { createRegister } from "../../../src/domain/assurance/records.mjs";
import { invalidations } from "../../../src/domain/assurance/evaluate.mjs";
import { createReplay } from "../../../src/domain/chains/replay.mjs";
import { cometPosition, morphoPosition } from "../../../src/domain/lending/observed.mjs";
import { fixedAccount } from "../../../src/domain/lending/position.mjs";
import { PROFILES } from "../../../src/domain/lending/profiles.mjs";
import { createLedger } from "../../../src/domain/replay/ledger.mjs";
import { crawl } from "../../../src/domain/replay/faults.mjs";
import { prng } from "../../../src/domain/replay/lib/prng.mjs";
import { cascade } from "../../../src/domain/risk/cascade.mjs";

const { values } = parseArgs({ options: { size: { type: "string", default: "200" } } }), N = Number(values.size), day = (n) => new Date(Date.UTC(2026, 0, 1 + n)).toISOString().replace(".000", ""), H = (c) => c.repeat(64), WAD = 10n ** 18n, RAY = 10n ** 27n;
const evidence = ["synthetic:doc"], base = (kind, id, d, x) => ({ kind, id, revision: 1, effective_at: day(d), known_at: day(d), evidence, ...x });
const JOBS = {
  /** n audited contracts that all rest on one oracle, which changes. */
  assurance(n) {
    const r = createRegister(), dep = (id, depends_on) => r.add(base("deployment", id, 0, { proxy: "direct", component: "Pool", code_hash: H("a"), depends_on })); dep("oracle", []);
    for (let i = 0; i < n; i++) { dep(`pool${i}`, ["oracle"]); r.add(base("claim", `audit${i}`, 1, { claim_type: "audit", report_status: "published", deployment_id: `pool${i}`, valid_until: day(300), findings: [], assumes: [{ subject_id: "oracle", surface: "oracle" }], scope: { source_revision: "synthetic", code_hash: H("a"), compiler: { version: "0.8.0", optimizer_runs: 200, evm_version: "synthetic", settings_digest: H("0") }, components: ["Pool"] } })); }
    r.add(base("change", "chg", 5, { subject_id: "oracle", surface: "oracle", stage: "executed", confidence: "confirmed", new_code_hash: H("b") }));
    return { work: n, unit: "dependent claims", run: () => { const x = invalidations(r, { from: day(4), to: day(9) }); if (x.length !== n) throw new Error(`${x.length} of ${n} found`); return {}; } };
  },
  /** A branch of n blocks replaces one of n blocks. */
  rewind(n) {
    const r = createReplay({ network: "eip155:1", start: { position: 0, hash: "g" }, maxRewind: 4 * n }), add = (tag, k) => { for (let i = 1; i <= k; i++) { const hash = `${tag}${i}`; r.apply({ network: "eip155:1", op: "header", hash, position: i, parent: i === 1 ? "g" : `${tag}${i - 1}` }); r.apply({ network: "eip155:1", op: "logs", block_hash: hash, total: 1, items: [{ ordinal: 0, account: "a", delta: "1" }] }); } };
    add("a", n); add("b", n + 1); let seq = 0; r.apply({ network: "eip155:1", op: "head", hash: `a${n}`, seq: seq++ });
    return { work: 2 * n, unit: "blocks taken out or in", run: () => { r.apply({ network: "eip155:1", op: "head", hash: `b${n + 1}`, seq: seq++ }); if (r.supports(`a${n}`).supported) throw new Error("not rewound"); r.apply({ network: "eip155:1", op: "head", hash: `a${n}`, seq: seq++ }); return { checkpoint_kb: Math.round(JSON.stringify(r.checkpoint()).length / 1024) }; } };
  },
  /** One page after another with a checkpoint each, one page in five sent twice. */
  ledger(n) {
    const pages = Array.from({ length: n / 20 }, (_, p) => Array.from({ length: 20 }, (_, i) => ({ source_id: "s1", partition: "p1", subject_id: `s${(p * 20 + i) % 50}`, event_id: `e${p}-${i}`, observed_at: day(1), source_revision: 1, status: "observed", value: "1", licence: "ok", owner: "synthetic", upstream_group: "g1", raw_digest: H("0") })));
    return { work: n, unit: "events", run: () => { const l = createLedger({ maxAgeSeconds: 600, allowedLicences: ["ok"] }); let t = 0; const r = crawl(l, pages, { stream: "s", rng: prng(1), clock: () => new Date(Date.UTC(2026, 1, 1) + 1000 * t++).toISOString(), plan: pages.map((_, page) => ({ page, fault: page % 5 ? "reordered_items" : "duplicate_page" })) }); if (r.status !== "complete") throw new Error(`${r.status} ${JSON.stringify(l.counts())}`); return { rows: l.counts().rows }; } };
  },
  aave(n) {
    const r = prng(1), legs = Array.from({ length: n * 10 }, () => [0, 1, 2].map((k) => ({ side: k ? "collateral" : "debt", scaled: BigInt(r.int(1, 10 ** 6)) * 10n ** 12n, index: RAY + BigInt(r.int(0, 10 ** 9)), price: { value: String(r.int(1, 10 ** 9)) }, unit: WAD, lt: 8000n, ltv: 7500n }))), p = PROFILES[Object.keys(PROFILES)[0]];
    return { work: legs.length, unit: "accounts", run: () => { for (const x of legs) fixedAccount(x, p); return {}; } };
  },
  /** Compound III and Morpho positions in which one price was not read. */
  partial(n) {
    const ctx = { block: 1, as_of: 100, max_price_age: 60 }, ok = (value, x) => ({ status: "observed", value, block: 1, ...x }), px = (v) => ok(v, { updated_at: 90 }), failed = { status: "failed", reason: "timeout" }, M = 10n ** 6n;
    const one = (i) => { cometPosition({ id: "c", principal: ok(BigInt(i + 1) * M), borrow_index: ok(10n ** 15n), base: { price: px(10n ** 8n), scale: M }, assets_listed: true, assets: [{ id: "x", balance: ok(WAD), price: px(10n ** 11n), scale: WAD, liquidateFactor: WAD / 2n }, { id: "y", balance: ok(WAD), price: failed, scale: WAD, liquidateFactor: WAD / 2n }] }, ctx); morphoPosition({ id: "m", shares: ok(BigInt(i + 1) * M * M), collateral: ok(WAD), price: failed, lltv: WAD / 2n, market: { borrowAssets: ok(M * M), borrowShares: ok(M * M * M), last_update: ok(100n), rate: ok(0n) } }, ctx); };
    return { work: n * 10, unit: "positions", run: () => { for (let i = 0; i < n * 5; i++) one(i); return {}; } };
  },
  /** n borrowers with thin bids: how many rounds the cascade needs, and how large its input is. */
  cascade(n) {
    const s = { assets: { a: { price: "100", oracle: "o", bids: Array.from({ length: 40 }, (_, k) => ({ price: `${99.5 - k / 2}`, size: `${n / 40}` })) } }, oracles: { o: "live" }, accounts: Array.from({ length: n }, (_, k) => ({ id: `x${k}`, debt: `${40 + (k % 40)}`, collateral: { a: { quantity: "1", threshold: "0.8" } } })), bonus: "0.05", close_factor: "0.5", liquidations_paused: false, min_repay: "0.01", shock: { prices: { a: "0.2" }, depth_lost: "0" }, max_rounds: 60 };
    return { work: n, unit: "borrowers", run: () => { const r = cascade(s); return { state: r.state, rounds: r.rounds?.length ?? r.rounds, input_kb: Math.round(JSON.stringify(s).length / 1024) }; } };
  },
};
for (const [name, make] of Object.entries(JOBS)) {
  const row = [N, 2 * N].map((n) => { const j = make(n), warm = performance.now(); do j.run(); while (performance.now() - warm < 300); const ms = Array.from({ length: 5 }, () => { const t = performance.now(); j.run(); return performance.now() - t; }).sort((a, b) => a - b)[2]; globalThis.gc?.(); const before = process.memoryUsage().heapUsed, more = j.run(); return { work: j.work, unit: j.unit, ms: Math.round(ms * 10) / 10, per_second: Math.round((j.work / ms) * 1000), ...more, heap_mb: Math.round((process.memoryUsage().heapUsed - before) / 1048576) }; });
  console.log(JSON.stringify({ name, one: row[0], two: row[1], time_ratio: Math.round((row[1].ms / row[0].ms) * 10) / 10 }));
}
