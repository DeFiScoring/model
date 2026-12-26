// Larger generated workloads. The same input must give the same digest in a new
// process, in another delivery order, after restarts, and from another revision
// of this repository.
//
//   node test/domain/replay/workload.mjs [--blocks N] [--cases N] [--against REV]
//
// --against runs the calculations that REV already had, from its own files in a
// temporary directory, and compares. Nothing in the checkout changes.
import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

const here = fileURLToPath(import.meta.url), root = fileURLToPath(new URL("../../../", import.meta.url));
const { values: o } = parseArgs({ options: { blocks: { type: "string", default: "4000" }, cases: { type: "string", default: "3000" }, against: { type: "string" }, job: { type: "string" }, root: { type: "string", default: root }, seed: { type: "string", default: "1" } } });
const load = (f) => import(pathToFileURL(join(o.root, "src", f)));
const { digest } = await load("lib/canonical.mjs"), { prng } = await load("domain/replay/lib/prng.mjs");
const NETS = ["eip155:1", "eip155:8453", "eip155:42161", "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "bip122:000000000019d6689c085ae165831e93"], START = { position: 0, hash: "g" }, REWIND = 64;

/** A long tape for one network, in groups. Groups keep their order, the messages inside one do not. */
function tape(network, blocks, seed) {
  const r = prng(seed), slot = network.startsWith("solana"), work = network.startsWith("bip122"), groups = []; let tip = { ...START }, chain = [tip], n = 0, group = [];
  const add = (parent, tag) => { const position = parent.position + (slot ? r.int(1, 3) : 1), hash = `${tag}${n++}`; group.push({ network, op: "header", hash, position, parent: parent.hash, ...(work ? { work: 1 } : {}), ...(slot ? { parent_position: parent.position } : {}) }, { network, op: "logs", block_hash: hash, total: 2, items: [0, 1].map((ordinal) => ({ ordinal, account: `acct${r.int(0, 40)}`, delta: String(r.int(-50, 50)) })) }); return { position, hash }; };
  while (n < blocks) { // now and then a branch of up to six blocks wins
    if (r.int(0, 24) === 0 && chain.length > 8) { chain = chain.slice(0, -r.int(1, 6)); tip = chain.at(-1); }
    for (let i = r.int(1, 8); i > 0; i--) { tip = add(tip, "b"); chain.push(tip); } if (!work) group.push({ network, op: "head", hash: tip.hash, seq: groups.length });
    if (!work && chain.length > 40 && r.int(0, 9) === 0) { const f = chain.at(-30); group.push({ network, op: "finalized", position: f.position, hash: f.hash }); chain = chain.slice(-31); } groups.push(group); group = [];
  }
  return groups;
}
const JOBS = {
  /** Every network alone, in the first order. */
  async replay() { const { createReplay } = await load("domain/chains/replay.mjs"); return NETS.map((n, i) => { const r = createReplay({ network: n, start: START, maxRewind: REWIND }); for (const m of tape(n, Number(o.blocks), 100 + i).flat()) r.apply(m); return { state: r.status().state, finalized: r.projection({ through: "finalized" }), tip: r.projection() }; }); },
  /** All networks mixed, messages shuffled inside a group, one in ten sent twice, and a restart from a checkpoint now and then. */
  async mixed() {
    const { createFleet, restoreFleet } = await load("domain/chains/fleet.mjs"), r = prng(Number(o.seed)); let f = createFleet(NETS.map((network) => ({ network, start: START, maxRewind: REWIND })));
    const queues = NETS.map((n, i) => tape(n, Number(o.blocks), 100 + i)); let restarts = 0; const sent = NETS.map(() => []);
    while (queues.some((q) => q.length)) {
      const i = r.pick(queues.map((q, k) => (q.length ? k : -1)).filter((k) => k >= 0)), g = queues[i].shift(), late = r.shuffle([...g]); for (const m of late) { f.apply(m); if (m.op === "header" || m.op === "logs") sent[i].push(m); } if (r.int(0, 9) === 0) f.apply(r.pick(sent[i].slice(-20)));
      if (r.int(0, Math.ceil(Number(o.blocks) / 12)) === 0) { restarts++; const { saved, expected } = JSON.parse(JSON.stringify(f.checkpoint())); f = restoreFleet(saved, { expected }); }
    }
    if (!restarts) throw new Error("no restart happened"); process.stderr.write(`${restarts} restarts`); return NETS.map((n) => ({ state: f.status()[n].state, finalized: f.projection(n, { through: "finalized" }), tip: f.projection(n) }));
  },
  /** Lending accounts under every Aave release. */
  async lending() {
    const { fixedAccount } = await load("domain/lending/position.mjs"), { PROFILES } = await load("domain/lending/profiles.mjs"), r = prng(7), out = []; const amount = () => BigInt(r.int(1, 1_000_000)) * 10n ** BigInt(r.int(6, 15)), ray = () => 10n ** 27n + BigInt(r.int(0, 10 ** 9)) * 10n ** 17n;
    let refused = 0;
    for (let i = 0; i < Number(o.cases); i++) {
      const legs = Array.from({ length: r.int(2, 5) }, (_, k) => ({ side: k === 0 || r.bool(0.4) ? "debt" : "collateral", scaled: amount(), index: ray(), price: { value: String(BigInt(r.int(1, 10 ** 9)) * 1_000n) }, unit: 10n ** 18n, lt: BigInt(r.int(0, 95) * 100), ltv: 0n }));
      for (const id of Object.keys(PROFILES).sort()) { let v; try { v = fixedAccount(legs, PROFILES[id]); } catch (e) { refused++; v = { refused: e.message }; } out.push(JSON.parse(JSON.stringify(v, (_, x) => (typeof x === "bigint" ? x.toString() : x)))); }
    }
    if (refused * 10 > out.length || out.filter((x) => x.hf && x.hf !== "0").length * 2 < out.length) throw new Error(`empty workload: ${refused} of ${out.length} refused`); process.stderr.write(`${out.length} accounts, ${refused} refused`); return out;
  },
  /** Liquidation cascades and clearing networks. */
  async risk() {
    const { cascade } = await load("domain/risk/cascade.mjs"), { clear } = await load("domain/risk/contagion.mjs"), r = prng(9), out = [];
    for (let i = 0; i < Number(o.cases) / 6; i++) {
      const s = { assets: { a: { price: "100", oracle: "o", bids: Array.from({ length: 6 }, (_, k) => ({ price: `${99 - 2 * k}`, size: `${r.int(1, 40)}` })) } }, oracles: { o: r.pick(["live", "frozen"]) }, accounts: Array.from({ length: r.int(1, 8) }, (_, k) => ({ id: `x${k}`, collateral: { a: { quantity: `${r.int(1, 30)}`, threshold: "0.8" } }, debt: `${r.int(0, 2_000)}` })), shock: { prices: { a: `0.${r.int(10, 60)}` }, depth_lost: `0.${r.int(0, 9)}` }, close_factor: "0.5", bonus: "0.05", liquidations_paused: false, max_rounds: r.pick([1, 3, 40]), min_repay: "1" };
      const c = cascade(s); out.push([c.state, c.debt, c.shortfall.value, c.accounts]); const nodes = Array.from({ length: r.int(2, 7) }, (_, k) => `n${k}`), owes = nodes.flatMap((from) => nodes.filter((to) => to !== from && r.bool(0.4)).map((to) => ({ id: `${from}-${to}`, from, to, amount: `${r.int(1, 90)}` }))); out.push(clear({ nodes, assets: Object.fromEntries(nodes.map((x) => [x, `${r.int(0, 60)}`])), owes }));
    }
    const states = Object.entries(Object.groupBy(out.filter(Array.isArray), (x) => x[0])).map(([k, v]) => `${v.length} ${k}`).sort(); if (states.length < 2) throw new Error("every cascade ended alike"); process.stderr.write(states.join(", ")); return out;
  },
};
if (o.job) { const started = Date.now(), v = await JOBS[o.job](); process.stdout.write(JSON.stringify({ digest: digest(JSON.parse(JSON.stringify(v))), ms: Date.now() - started, states: Array.isArray(v) && v[0]?.state ? v.map((x) => x.state) : null, mb: Math.round(process.resourceUsage().maxRSS / 1024) })); } else {
  const start = (job, more = []) => new Promise((ok, no) => { const p = spawn(process.execPath, [here, "--job", job, "--blocks", o.blocks, "--cases", o.cases, ...more], { stdio: ["ignore", "pipe", "pipe"] }); let out = "", err = ""; p.stdout.on("data", (d) => { out += d; }); p.stderr.on("data", (d) => { err += d; }); p.on("exit", (c) => (c === 0 ? ok({ job, more: more.filter((x) => !x.startsWith("/")), ...JSON.parse(out), note: err.trim() }) : no(new Error(`${job}: ${err}`)))); });
  const dir = o.against ? mkdtempSync(join(tmpdir(), "dsi-workload-")) : null;
  try {
    let old = [];
    if (dir) { const rev = execFileSync("git", ["-C", root, "rev-parse", "--verify", `${o.against}^{commit}`], { encoding: "utf8" }).trim(), tar = execFileSync("git", ["-C", root, "archive", rev, "src", "contracts", "package.json"], { maxBuffer: 2 ** 28 }); execFileSync("tar", ["-x", "-C", dir], { input: tar }); execFileSync("ln", ["-s", join(root, "node_modules"), join(dir, "node_modules")]); old = ["replay", "lending", "risk"].map((j) => [j, ["--root", dir]]); }
    const todo = [["replay"], ["mixed", ["--seed", "1"]], ["mixed", ["--seed", "2"]], ["mixed", ["--seed", "3"]], ["lending"], ["lending"], ["risk"], ["risk"], ...old], done = []; await Promise.all([1, 2, 3].map(async () => { for (let t; (t = todo.shift());) done.push(await start(...t)); }));
    const family = (j) => (j === "mixed" ? "replay" : j), by = Object.groupBy(done, (d) => family(d.job)), same = Object.fromEntries(Object.entries(by).map(([k, v]) => [k, new Set(v.map((x) => x.digest)).size === 1])); console.log(JSON.stringify({ blocks_per_network: Number(o.blocks), cases: Number(o.cases), against: o.against ?? null, same, runs: done.map(({ more, ...d }) => ({ ...d, digest: d.digest.slice(0, 16), args: more.join(" ") })) }, null, 1)); process.exitCode = Object.values(same).every(Boolean) ? 0 : 1;
  } finally { if (dir) rmSync(dir, { recursive: true, force: true }); }
}
