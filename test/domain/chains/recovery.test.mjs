// Recovery: identity, outages, partial backfills, changed history and lost evidence.
import test from "node:test";
import assert from "node:assert/strict";
import { claimSupport, confirmNetwork, indexerRevision, joinBackfill, resumePlan } from "../../../src/domain/chains/recovery.mjs";
import { createFleet, restoreFleet } from "../../../src/domain/chains/fleet.mjs";
import { ReplayError, createReplay, restoreReplay } from "../../../src/domain/chains/replay.mjs";
import { NETWORKS } from "../../../src/domain/chains/profiles.mjs";
import { forAll } from "../../../src/domain/replay/lib/prng.mjs";

const ETH = "eip155:1", BASE = "eip155:8453", SOL = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", START = { position: 100, hash: "g100" };
const H = (network, hash, position, parent, x = {}) => ({ network, op: "header", hash, position, parent, ...x }), L = (network, block_hash, ...ds) => ({ network, op: "logs", block_hash, total: ds.length, items: ds.map((d, ordinal) => ({ ordinal, account: "acct", delta: String(d) })) }), HEAD = (network, hash, x = {}) => ({ network, op: "head", hash, ...x }), FIN = (network, position, hash) => ({ network, op: "finalized", position, hash });
const refuses = (cases) => { for (const [i, [f, re]] of cases.entries()) assert.throws(f, re, `case ${i}`); };

test("identity: a shared final block decides, not the label", () => {
  const rec = { chain_id: "1", blocks: [{ position: 10, hash: "a" }, { position: 20, hash: "b" }] }, ask = (chain_id, ...blocks) => confirmNetwork(ETH, rec, { chain_id, blocks: blocks.map(([position, hash]) => ({ position, hash })) });
  assert.deepEqual(ask("1", [20, "b"], [10, "a"], [30, "x"]), { network: ETH, state: "same", usable: true, agree: [10, 20], differ: [] }); assert.deepEqual([ask("1", [10, "a"], [20, "z"]).state, ask("1", [10, "a"], [20, "z"]).usable], ["other_history", false], "a copy that split off after block 10 keeps the ID");
  assert.equal(ask("8453", [10, "a"]).state, "other_network"); assert.equal(ask("1").state, "unproven"); assert.equal(ask("1", [30, "x"]).usable, false);
  refuses([[() => confirmNetwork("eip155:999", rec, rec), /unsupported_network/], [() => ask(""), /chain_id_required/], [() => ask("1", [1.5, "a"]), /bad_block/], [() => confirmNetwork(ETH, { chain_id: "1", blocks: [rec.blocks[0], rec.blocks[0]] }, rec), /block_listed_twice/]]);
});
test("outage: each way to go on, and each reason not to", () => {
  const stored = { finalized: { position: 100, hash: "f" }, head: { position: 110, hash: "h" } }, plan = (o, page = 50) => resumePlan(ETH, stored, { oldest: 0, head: 1_000, at_finalized: "f", at_head: "h", ...o }, { page });
  assert.deepEqual(plan({}), { network: ETH, state: "continue", from: 111, to: 1_000, pages: 18, orphan_after: null }); assert.deepEqual(plan({ at_head: "other" }), { network: ETH, state: "rewind", from: 101, to: 1_000, pages: 18, orphan_after: 100 });
  assert.equal(plan({ at_head: null }).state, "rewind", "a head that nobody confirms is not kept"); assert.deepEqual(plan({ head: 105, at_head: null }), { network: ETH, state: "rewind", from: 101, to: 105, pages: 1, orphan_after: 100 }); assert.deepEqual([plan({ head: 110 }).state, plan({ head: 110 }).from, plan({ head: 110 }).pages], ["continue", null, 0]);
  assert.equal(plan({ at_finalized: "x" }).state, "conflict"); assert.equal(plan({ at_finalized: "x", oldest: 500 }).state, "conflict", "a contradiction comes before every other reason"); assert.equal(plan({ head: 99, at_finalized: null }).state, "provider_behind"); assert.equal(plan({ oldest: 101, at_finalized: null }).state, "needs_archive"); assert.equal(plan({ oldest: 100 }).state, "continue"); assert.equal(plan({ at_finalized: null }).state, "unconfirmed"); assert.equal(plan({ head: 100, at_head: null }).from, null);
  assert.equal(plan({ head: 211 }, 101).pages, 1); assert.equal(plan({ head: 212 }, 101).pages, 2);
  refuses([[() => plan({}, 0), /page_required/], [() => plan({ oldest: 5, head: 4 }), /bad_provider_range/], [() => resumePlan(ETH, { ...stored, head: { position: 99, hash: "h" } }, {}, { page: 1 }), /bad_stored_state/]]);
});
const run = (tag, from, to, parent) => { const headers = []; for (let p = from; p <= to; p++) { headers.push({ position: p, hash: `${tag}${p}`, parent }); parent = `${tag}${p}`; } return headers; }, part = (source, headers, bodies = headers.map((h) => h.hash)) => ({ source, headers, bodies });
test("backfill: parts join, and nothing behind a gap is usable", () => {
  const all = run("a", 10, 29, "a9"), cut = (a, b) => all.slice(a - 10, b - 9), join = (parts, o = {}) => joinBackfill({ network: ETH, from: 10, to: 29, parts, ...o });
  const whole = join([part("x", cut(20, 29)), part("y", cut(10, 21))]); assert.deepEqual([whole.state, whole.usable_to], ["complete", 29], "any order, with an overlap");
  const gap = join([part("x", cut(10, 14)), part("y", cut(17, 29))]); assert.deepEqual([gap.state, gap.usable_to], ["gap", 14]); assert.deepEqual(gap.ranges, [{ kind: "complete", from: 10, to: 14 }, { kind: "missing", from: 15, to: 16 }, { kind: "complete", from: 17, to: 29 }]);
  assert.equal(join([part("x", cut(11, 29))]).usable_to, null, "the first block is missing"); assert.equal(join([part("x", cut(10, 29), [])]).usable_to, null); assert.equal(join([part("x", cut(10, 29), ["a10"]), part("y", [], ["a11"])]).usable_to, 11, "headers and events can come from two sources"); assert.deepEqual([join([part("x", cut(15, 29))], { retained_from: 15 }).state, join([part("x", cut(15, 29))], { retained_from: 15 }).usable_to], ["pruned", null]);
  const other = join([part("x", cut(10, 29)), part("y", run("b", 25, 26, "a24"))]); assert.deepEqual([other.state, other.usable_to, other.disputed.map((d) => d.position)], ["disputed", null, [25, 26]]); assert.deepEqual(other.disputed[0].claims, [{ hash: "a25", sources: ["x"] }, { hash: "b25", sources: ["y"] }]);
  assert.equal(join([part("x", all), part("y", [{ ...all[5], parent: "z" }])]).state, "disputed", "one hash with two parents"); const torn = join([part("x", cut(10, 19)), part("y", run("c", 20, 29, "c19"))]); assert.deepEqual([torn.state, torn.usable_to], ["broken_link", 19]);
  const slots = [{ position: 10, hash: "s10", parent: "s9", parent_position: 9 }, { position: 13, hash: "s13", parent: "s10", parent_position: 10 }]; assert.deepEqual([joinBackfill({ network: SOL, from: 10, to: 13, parts: [part("x", slots)] }).usable_to, joinBackfill({ network: SOL, from: 10, to: 13, parts: [part("x", slots.slice(0, 1))] }).usable_to], [13, 10], "a skipped slot needs the block that jumps over it");
  refuses([[() => join([{ headers: [], bodies: [] }]), /source_required/], [() => join([part("x", [{ position: 1, hash: "a" }])]), /bad_header/]]);
});
test("an indexer that changes its past", () => {
  const row = (position, block_hash, value, log_index = 0) => ({ position, block_hash, tx_index: 0, log_index, value }), first = [row(1, "a1", "5"), row(2, "a2", "6"), row(3, "x3", "7")], ours = { 1: "a1", 2: "a2", 3: "a3", 4: "a4" };
  const cmp = (rows, o = {}) => indexerRevision({ network: ETH, before: { indexed_to: 3, rows: first }, after: { indexed_to: o.to ?? 3, rows }, finalized: o.finalized ?? 2, fields: ["value"], canonicalAt: (p) => ours[p] ?? null });
  assert.equal(cmp(first).state, "unchanged"); assert.deepEqual([cmp([...first, row(4, "a4", "1")], { to: 4 }).state, cmp([...first, row(4, "a4", "1")], { to: 4 }).changes], ["extended", []], "new blocks are not corrections"); assert.equal(cmp(first.slice(0, 2), { to: 2 }).state, "went_back");
  const fork = cmp([first[0], first[1], row(3, "a3", "8")]); assert.deepEqual([fork.state, fork.needs_person, fork.changes.map((c) => [c.kind, c.block])], ["corrected", false, [["appeared", "canonical"], ["vanished", "orphaned"]]]);
  const silent = cmp([row(1, "a1", "9"), first[1], first[2]]); assert.deepEqual([silent.state, silent.needs_person, silent.changes[0].kind, silent.changes[0].final], ["rewrote_final_history", true, "altered", true]); assert.equal(cmp(first.slice(1)).state, "rewrote_final_history", "a row of a final block vanished"); assert.equal(cmp([...first, row(2, "a2", "1", 1)]).state, "rewrote_final_history", "a late row for a final block: the first read was short");
  assert.equal(cmp([first[0], first[1]], { finalized: 3 }).state, "corrected", "taking out an orphaned row is a repair at any height"); assert.equal(cmp([...first, row(3, "y3", "1")]).state, "rewrote_final_history", "adding an orphaned row never is"); assert.equal(cmp([first[0], row(2, "a2", "9"), first[2]], { finalized: 1 }).state, "corrected");
  refuses([[() => cmp([first[0], first[0]]), /row_repeated/], [() => cmp([{ ...first[0], network: BASE }]), /wrong_chain/], [() => cmp([{ ...first[0], value: undefined }]), /field_missing:value/], [() => cmp([{ ...first[0], position: -1 }]), /bad_position/], [() => indexerRevision({ network: ETH, before: { indexed_to: 1, rows: [] }, after: { indexed_to: 1, rows: [] }, finalized: 1, fields: [], canonicalAt: () => null }), /fields_required/]]);
});
const feed = (x, ms) => { for (const m of ms) { try { x.apply(m); } catch (e) { if (!(e instanceof ReplayError)) throw e; } } return x; };
test("a claim is withdrawn when a block behind it is orphaned, and comes back with it", () => {
  const x = feed(createReplay({ network: ETH, start: START, maxRewind: 5 }), [H(ETH, "a101", 101, "g100"), L(ETH, "a101", 1), H(ETH, "a102", 102, "a101"), L(ETH, "a102", 1), HEAD(ETH, "a102", { seq: 1 })]), claims = [{ id: "one", evidence: [{ network: ETH, block_hash: "a101" }] }, { id: "two", evidence: [{ network: ETH, block_hash: "a101" }, { network: ETH, block_hash: "a102" }] }, { id: "none", evidence: [] }], now = () => claimSupport(claims, (_, h) => x.supports(h)).map((c) => [c.state, c.finality, c.reasons]);
  assert.deepEqual(now(), [["current", "observed", []], ["current", "observed", []], ["withdrawn", null, ["no_evidence"]]]); feed(x, [H(ETH, "b102", 102, "a101"), L(ETH, "b102", 1), HEAD(ETH, "b102", { seq: 2 }), FIN(ETH, 101, "a101")]);
  assert.deepEqual(now().slice(0, 2), [["current", "finalized", []], ["withdrawn", null, ["orphaned"]]], "same height, other block"); feed(x, [HEAD(ETH, "a102", { seq: 3 })]); assert.deepEqual(now()[1], ["current", "observed", []]); feed(x, [HEAD(ETH, "b102", { seq: 2 })]); assert.equal(now()[1][0], "current", "an old head that comes late changes nothing");
  refuses([[() => claimSupport([claims[0], claims[0]], () => ({})), /claim_listed_twice/], [() => claimSupport([{ id: "x" }], () => ({})), /evidence_required/], [() => claimSupport([{ id: "x", evidence: [{ network: ETH }] }], () => ({})), /bad_evidence/]]); assert.equal(claimSupport([claims[0]], () => ({}))[0].state, "withdrawn", "no answer is not support");
});
test("property: no orphaned observation supports a current claim, on every network, through restarts and late messages", () => {
  let current = 0, lost = 0, halted = 0; const nets = Object.keys(NETWORKS).filter((n) => NETWORKS[n].replay === "supported" && NETWORKS[n].regimes[0].kind !== "work_depth");
  forAll({ runs: 4000, seed: 46, gen: (r) => {
    const net = r.pick(nets), slot = NETWORKS[net].position === "slot", at = new Map([[START.hash, 100]]), up = new Map(), msgs = []; let seq = 0;
    for (let i = 0; i < r.int(4, 16); i++) { const parent = r.pick([...at.keys()].slice(-5)), hash = `h${i}`, position = at.get(parent) + (slot ? r.int(1, 3) : 1); at.set(hash, position); up.set(hash, parent); msgs.push(H(net, hash, position, parent, slot ? { parent_position: at.get(parent) } : {}), L(net, hash, 1)); if (r.bool(0.6)) msgs.push(HEAD(net, hash, { seq: seq++ })); if (r.bool(0.15)) msgs.push(FIN(net, position, hash)); }
    return { net, up, hashes: [...up.keys()], at, msgs: r.bool() ? msgs : r.shuffle(msgs), cut: r.int(0, msgs.length), picks: Array.from({ length: 6 }, () => [r.int(0, 99), r.int(0, 99)]) };
  }, prop: ({ net, up, hashes, at, msgs, cut, picks }) => {
    let x = feed(createReplay({ network: net, start: START, maxRewind: 50 }), msgs.slice(0, cut)); const c = x.checkpoint(); x = feed(restoreReplay(JSON.parse(JSON.stringify(c)), { expected: c.digest, network: net }), [...msgs.slice(cut), ...msgs.slice(0, 3)]);
    // The other way to know the canonical chain: walk back from the newest announced head, or from the newest final block if that is on another branch.
    const heads = msgs.filter((m) => m.op === "head").sort((p, q) => p.seq - q.seq), marks = msgs.filter((m) => m.op === "finalized").sort((p, q) => p.position - q.position), path = (h) => { const s = new Set(); while (h) { s.add(h); h = up.get(h); } return s; }; const top = marks.at(-1)?.hash ?? START.hash, chain = heads.length && path(heads.at(-1).hash).has(top) ? path(heads.at(-1).hash) : path(top);
    const claims = picks.map(([a, b], i) => ({ id: `c${i}`, evidence: [hashes[a % hashes.length], hashes[b % hashes.length]].map((block_hash) => ({ network: net, block_hash })) })); if (x.status().state === "halted") halted++;
    for (const [i, s] of claimSupport(claims, (_, h) => x.supports(h)).entries()) { const on = claims[i].evidence.every((e) => chain.has(e.block_hash)); if (s.state === "current") { current++; assert.ok(on, `${s.id} rests on an orphan`); if (s.finality === "finalized") assert.ok(claims[i].evidence.every((e) => at.get(e.block_hash) <= at.get(top))); } else lost++; }
  } });
  assert.ok(current > 1_000 && lost > 1_000 && halted > 50, `${current} ${lost} ${halted}`);
});
test("a layer-2 claim falls with its Ethereum block, also after a restart, and other networks keep theirs", () => {
  const start = (network) => ({ network, start: START, maxRewind: 5 }), SOLH = (hash, position, parent, parent_position) => H(SOL, hash, position, parent, { parent_position }); let f = createFleet([start(ETH), start(BASE), start(SOL)]);
  for (const m of [H(ETH, "e101", 101, "g100"), L(ETH, "e101", 1), HEAD(ETH, "e101", { seq: 1 }), H(BASE, "b101", 101, "g100"), L(BASE, "b101", 1), HEAD(BASE, "b101", { seq: 1 }), { network: BASE, op: "origin", block_hash: "b101", origin: { position: 101, hash: "e101" } }, SOLH("s103", 103, "g100", 100), L(SOL, "s103", 1), HEAD(SOL, "s103", { seq: 1 })]) assert.equal(f.apply(m).accepted, true);
  const claims = [{ id: "l2", evidence: [{ network: BASE, block_hash: "b101" }] }, { id: "both", evidence: [{ network: BASE, block_hash: "b101" }, { network: SOL, block_hash: "s103" }] }, { id: "sol", evidence: [{ network: SOL, block_hash: "s103" }] }], now = () => claimSupport(claims, f.supports).map((c) => [c.state, c.reasons]); assert.ok(now().every(([s]) => s === "current"));
  const { saved, expected } = f.checkpoint(); f = restoreFleet(JSON.parse(JSON.stringify(saved)), { expected }); for (const m of [H(ETH, "x101", 101, "g100"), L(ETH, "x101", 1), HEAD(ETH, "x101", { seq: 2 })]) f.apply(m);
  assert.deepEqual(now(), [["withdrawn", ["parent_orphaned"]], ["withdrawn", ["parent_orphaned"]], ["current", []]]);
});
