// Checkpoints, provider disagreement, completeness, indexer rows and network isolation.
import test from "node:test";
import assert from "node:assert/strict";
import { createFleet, restoreFleet } from "../../../src/domain/chains/fleet.mjs";
import { compareEvents, compareIndexer, completeness, eventKey } from "../../../src/domain/chains/history.mjs";
import { compareProviders } from "../../../src/domain/chains/providers.mjs";
import { ReplayError, createReplay, restoreReplay } from "../../../src/domain/chains/replay.mjs";
import { digest } from "../../../src/lib/canonical.mjs";
import { forAll, prng } from "../../../src/domain/replay/lib/prng.mjs";

const ETH = "eip155:1", BASE = "eip155:8453", ARB = "eip155:42161", BTC = "bip122:000000000019d6689c085ae165831e93", SOL = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp";
const START = { position: 100, hash: "g100" }, code = (c) => (e) => e.code === c || e.message === c;
const H = (network, hash, position, parent, x = {}) => ({ network, op: "header", hash, position, parent, ...x });
const L = (network, block_hash, ...ds) => ({ network, op: "logs", block_hash, total: ds.length, items: ds.map((delta, ordinal) => ({ ordinal, account: "acct", delta: String(delta) })) });
const HEAD = (network, hash, x = {}) => ({ network, op: "head", hash, ...x }), FIN = (network, position, hash) => ({ network, op: "finalized", position, hash });
const line = (net, tag, from, n, parent) => { const out = []; for (let i = 0; i < n; i++) { const h = `${tag}${from + i}`; out.push(H(net, h, from + i, parent), L(net, h, 1)); parent = h; } return out; };

/** Forks, heads, marks, repeats and lost messages in a random order. */
function tape(r, net) {
  const work = net === BTC, slot = net === SOL, out = [], tips = [START.hash], at = new Map([[START.hash, 100]]);
  for (let i = 0; i < r.int(3, 14); i++) {
    const parent = r.pick(tips.slice(-4)), position = at.get(parent) + (slot ? r.int(1, 3) : 1), hash = `h${i}`; tips.push(hash); at.set(hash, position);
    out.push(H(net, hash, position, parent, { ...(work ? { work: r.int(1, 3) } : {}), ...(slot ? { parent_position: at.get(parent) } : {}) }), L(net, hash, r.int(-3, 3), r.int(1, 5)));
    if (!work && r.bool(0.6)) out.push(HEAD(net, hash, r.bool() ? { seq: i } : {})); if (!work && r.bool(0.2)) { const h = r.pick(tips); out.push(FIN(net, at.get(h), h)); }
  }
  const xs = r.bool(0.5) ? out : r.shuffle(out); return [...xs, ...xs.filter(() => r.bool(0.1))].filter(() => r.bool(0.96));
}
const feed = (x, ms) => { for (const m of ms) { try { x.apply(m); } catch (e) { if (!(e instanceof ReplayError)) throw e; } } return x; };
const view = (x) => JSON.stringify([x.status(), x.projection(), x.projection({ through: "finalized" }), x.snapshot()]);

test("property: a replay that stops anywhere and continues from its checkpoint ends in the same state", () => {
  const seen = {};
  forAll({ runs: 1500, seed: 21, gen: (r) => { const net = r.pick([ETH, BTC, SOL]), t = tape(r, net); return { net, t, cut: r.int(0, t.length), again: r.int(0, t.length) }; }, prop: ({ net, t, cut, again }) => {
    const whole = feed(createReplay({ network: net, start: START, maxRewind: 4 }), t); let part = createReplay({ network: net, start: START, maxRewind: 4 });
    for (const [a, b] of [[0, Math.min(cut, again)], [Math.min(cut, again), Math.max(cut, again)], [Math.max(cut, again), t.length]]) { feed(part, t.slice(a, b)); const c = JSON.parse(JSON.stringify(part.checkpoint())); part = restoreReplay(c, { expected: c.digest, network: net }); }
    seen[whole.status().state] = (seen[whole.status().state] ?? 0) + 1; assert.equal(view(part), view(whole)); assert.equal(part.checkpoint().digest, whole.checkpoint().digest);
  } });
  assert.ok(["ok", "gap", "halted"].every((s) => seen[s] > 50), JSON.stringify(seen));
});
test("a checkpoint is accepted only with the digest recorded for it, on its own network", () => {
  const c = feed(createReplay({ network: ETH, start: START, maxRewind: 4 }), [...line(ETH, "a", 101, 3, "g100"), HEAD(ETH, "a103")]).checkpoint(), changed = structuredClone(c); changed.state.logs[1][1][0].delta = "9";
  const { digest: _old, ...body } = changed; changed.digest = digest(body);
  assert.throws(() => restoreReplay(changed, { expected: c.digest, network: ETH }), code("checkpoint_digest_mismatch"), "a checkpoint that agrees with itself is not enough"); assert.throws(() => restoreReplay(c, { network: ETH }), code("checkpoint_digest_mismatch"));
  assert.throws(() => restoreReplay(c, { expected: c.digest, network: BASE }), code("wrong_chain")); assert.throws(() => restoreReplay({ ...c, schema: "x" }, { expected: c.digest, network: ETH }), code("unknown_checkpoint"));
  const x = restoreReplay(c, { expected: c.digest, network: ETH }), before = x.checkpoint().digest; c.state.finalized.position = 1; assert.equal(x.checkpoint().digest, before, "the restored replay shares nothing with the file");
});

const rep = (provider, upstream, hashes, o = {}) => ({ provider, upstream, network: ETH, headers: hashes.map((hash, i) => ({ position: 100 + i, hash })), head: { position: 99 + hashes.length, hash: hashes.at(-1) }, finalized: null, ...o });
const cmp = (...rs) => compareProviders(rs, { network: ETH, minIndependent: 2 });
test("providers: agreement needs the same hash from independent upstreams", () => {
  assert.deepEqual(cmp(rep("p", "u1", ["a", "b"]), rep("q", "u2", ["a", "b"])).agreed_to, { position: 101, hash: "b", upstreams: 2 });
  const one = cmp(rep("p", "u1", ["a", "b"]), rep("q", "u1", ["a", "b"])); assert.equal(one.verdict, "insufficient"); assert.equal(one.agreed_to, null); assert.equal(cmp(rep("p", null, ["a"]), rep("q", undefined, ["a"])).verdict, "insufficient", "an undeclared upstream is not independent");
  const lag = cmp(rep("p", "u1", ["a", "b", "c"]), rep("q", "u2", ["a"])); assert.equal(lag.verdict, "lagging"); assert.deepEqual(lag.behind, [{ provider: "q", by: 2 }]); assert.equal(lag.agreed_to.position, 100);
});
test("providers: a fork is not decided by majority, and a finalized conflict is worse", () => {
  const f = cmp(rep("p", "u1", ["a", "b"]), rep("q", "u2", ["a", "b"]), rep("r", "u3", ["a", "x"])); assert.equal(f.verdict, "fork"); assert.equal(f.agreed_to.position, 100); assert.deepEqual(f.conflicts[0].claims.map((c) => c.upstreams), [2, 1]);
  const fin = (position, hash) => ({ finalized: { position, hash } });
  assert.equal(cmp(rep("p", "u1", ["a", "b"], fin(101, "b")), rep("q", "u2", ["a", "x"])).verdict, "finalized_conflict"); assert.equal(cmp(rep("p", "u1", ["a", "b"], fin(100, "a")), rep("q", "u2", ["a", "x"])).verdict, "fork");
  const e = cmp({ ...rep("p", "u1", ["a", "b"]), head: { position: 101, hash: "z" } }, rep("q", "u2", ["a", "b"])); assert.equal(e.verdict, "equivocation"); assert.deepEqual(e.equivocating, ["p"]);
});
test("providers: refusals", () => {
  assert.throws(() => compareProviders([], { network: ETH, minIndependent: 1 }), /two_independent/); assert.throws(() => compareProviders([], { network: "eip155:999", minIndependent: 2 }), /unsupported/); assert.throws(() => cmp({ ...rep("p", "u", ["a"]), network: BASE }), /wrong_chain/); assert.throws(() => cmp(rep("p", "u", ["a"]), rep("p", "v", ["a"])), /twice/); assert.throws(() => cmp({ ...rep("p", "u", ["a"]), head: null }), /head/); assert.throws(() => cmp({ ...rep("p", "u", ["a"]), headers: [{ position: 1 }] }), /header/);
  assert.equal(cmp().verdict, "insufficient");
});

test("completeness: a missing body, a missing header, a pruned range and a skipped slot are four things", () => {
  const h = (position, parent = position - 1) => ({ position, hash: `h${position}`, parent: `h${parent}`, parent_position: parent }), all = [1, 2, 3, 4, 5].map((p) => h(p)), c = (o) => completeness({ network: ETH, from: 1, to: 5, headers: all, bodies: all.map((x) => x.hash), ...o });
  assert.equal(c({}).state, "complete"); assert.deepEqual(c({ bodies: ["h1", "h2", "h4", "h5"] }).ranges[1], { kind: "header_only", from: 3, to: 3 }); assert.equal(c({ bodies: ["h1"] }).state, "gap"); assert.equal(c({ headers: all.slice(0, 4) }).counts.missing, 1);
  const p = c({ headers: all.slice(2), retained_from: 3 }); assert.equal(p.state, "pruned"); assert.equal(p.counts.pruned, 2); assert.equal(c({ headers: all.slice(2), retained_from: 2 }).state, "gap", "a position the source should have is missing, not pruned");
  assert.equal(c({ headers: [...all.slice(0, 2), { ...h(3), parent: "other" }, ...all.slice(3)] }).state, "broken_link"); assert.throws(() => c({ headers: [...all, { ...h(3), hash: "z" }] }), /two_branches/); assert.throws(() => c({ to: 0 }), /bad_range/);
  const s = (headers) => completeness({ network: SOL, from: 1, to: 5, headers, bodies: headers.map((x) => x.hash) }); assert.deepEqual(s([h(1), h(2), h(5, 2)]).counts, { complete: 3, header_only: 0, skipped: 2, missing: 0, pruned: 0 }); assert.equal(s([h(1), h(2), h(5, 4)]).state, "gap", "slot 4 had a block and we do not hold it"); assert.equal(s([h(1), h(2)]).counts.missing, 3);
});
test("event names differ between networks, and order exists only inside one", () => {
  const e = { block_hash: "0xaa", tx_index: 0, log_index: 0 }; assert.notEqual(eventKey(ETH, e), eventKey(BASE, e)); assert.equal(eventKey(ETH, e), eventKey(ETH, { ...e, value: "9" })); assert.throws(() => eventKey(ETH, { ...e, log_index: undefined }), /log_index/); assert.throws(() => eventKey(ETH, { ...e, block_hash: "" }), /block_hash/); assert.throws(() => eventKey("eip155:999", e), /unsupported/);
  assert.doesNotThrow(() => eventKey(SOL, { block_hash: "b", tx_index: 0, instruction_index: 1, inner_index: null })); assert.throws(() => eventKey(SOL, { block_hash: "b", tx_index: 0, instruction_index: 1 }), /inner_index/);
  const at = (o) => ({ network: SOL, position: 1, block_hash: "b", tx_index: 0, instruction_index: 0, inner_index: null, ...o }), xs = [at({ position: 2, block_hash: "c" }), at({ tx_index: 1 }), at({ inner_index: 1 }), at({ inner_index: 0 }), at({}), at({ instruction_index: 1 })];
  assert.deepEqual([...xs].sort(compareEvents), [xs[4], xs[3], xs[2], xs[5], xs[1], xs[0]]); assert.equal(compareEvents(at({}), at({})), 0); assert.throws(() => compareEvents(at({}), at({ network: ETH })), /between_networks/); assert.throws(() => compareEvents(at({}), at({ block_hash: "z" })), /two_blocks/);
});
test("indexer rows: each kind of fault has its own list", () => {
  const ev = (tx_index, value) => ({ tx_index, log_index: 0, value }), blocks = [{ position: 1, hash: "a", events: [ev(0, "1"), ev(1, "2")] }, { position: 2, hash: "b", events: [ev(0, "3")] }], good = blocks.flatMap((b) => b.events.map((e) => ({ ...e, position: b.position, block_hash: b.hash })));
  const c = (rows, o = {}) => compareIndexer({ network: ETH, blocks, rows, indexed_to: 2, fields: ["value"], ...o }); assert.equal(c(good).state, "consistent"); assert.equal(c([...good].reverse()).state, "consistent");
  assert.equal(c(good.slice(1)).missing.length, 1); assert.equal(c([...good, good[0]]).repeated.length, 1); assert.equal(c([...good, { ...good[2], block_hash: "old" }]).orphaned.length, 1); assert.equal(c([...good, { ...good[2], tx_index: 7 }]).invented.length, 1); assert.equal(c([{ ...good[0], value: "8" }, ...good.slice(1)]).altered.length, 1);
  const behind = c(good.slice(0, 2), { indexed_to: 1 }); assert.equal(behind.state, "behind"); assert.deepEqual(behind.judged, { from: 1, to: 1 }); assert.equal(c(good, { indexed_to: 1 }).above_watermark, 1); assert.equal(c([...good, { ...good[0], position: 9 }]).unjudged, 1);
  assert.throws(() => c([{ ...good[0], network: BASE }]), /wrong_chain/); assert.throws(() => c([{ ...good[0], value: undefined }]), /field_missing/); assert.throws(() => c([], { blocks: [] }), /no_canonical/); assert.throws(() => c([], { fields: [] }), /fields_required/); assert.throws(() => c([], { indexed_to: undefined }), /indexed_to/);
});

const three = () => createFleet([ETH, BASE, ARB, BTC].map((network) => ({ network, start: START, maxRewind: 4 })));
test("isolation: a halt or a bad message on one network changes no other", () => {
  const f = three(), send = (ms) => ms.map((m) => f.apply(m)); send([...line(BASE, "b", 101, 3, "g100"), HEAD(BASE, "b103"), ...line(ETH, "a", 101, 3, "g100"), HEAD(ETH, "a103")]); const before = JSON.stringify([f.status()[BASE], f.projection(BASE)]);
  send([FIN(ETH, 103, "a103"), FIN(ETH, 102, "zz")]); assert.equal(f.status()[ETH].state, "halted"); assert.equal(JSON.stringify([f.status()[BASE], f.projection(BASE)]), before);
  assert.deepEqual(f.apply(H(SOL, "x", 101, "g100")), { accepted: false, network: SOL, reason: "network_not_configured" }); assert.equal(f.apply(null).accepted, false); assert.equal(f.apply(HEAD(BTC, "x")).reason, "head_is_selected_by_work"); assert.equal(f.apply({ ...H(BASE, "b103", 109, "q") }).reason, "header_contradiction"); assert.equal(JSON.stringify([f.status()[BASE], f.projection(BASE)]), before);
  assert.throws(() => createFleet([{ network: ETH, start: START, maxRewind: 1 }, { network: ETH, start: START, maxRewind: 1 }]), code("network_listed_twice")); assert.throws(() => f.projection(SOL), code("network_not_configured"));
});
test("a layer-2 block is supported only while its parent block is", () => {
  const origin = (net, block_hash, position, hash) => ({ network: net, op: "origin", block_hash, origin: { position, hash } }), f = three();
  for (const m of [...line(ETH, "a", 101, 3, "g100"), HEAD(ETH, "a103"), ...line(BASE, "b", 101, 2, "g100"), HEAD(BASE, "b102"), FIN(BASE, 102, "b102"), origin(BASE, "b101", 101, "a101"), origin(BASE, "b102", 103, "a103")]) assert.equal(f.apply(m).accepted, true);
  assert.deepEqual(f.supports(BASE, "b102"), { supported: true, finality: "observed" }, "the layer 2 says finalized, but its parent block is not"); f.apply(FIN(ETH, 101, "a101")); assert.equal(f.supports(BASE, "b101").finality, "finalized");
  for (const m of [...line(ETH, "x", 103, 2, "a102"), HEAD(ETH, "x104")]) f.apply(m); assert.deepEqual(f.supports(BASE, "b102"), { supported: false, reason: "parent_orphaned" }); assert.equal(f.supports(BASE, "b101").supported, true);
  assert.equal(f.apply(origin(BASE, "b101", 101, "other")).reason, "origin_contradiction"); assert.equal(f.apply(origin(ETH, "a101", 1, "q")).reason, "network_has_no_parent_chain"); assert.equal(f.apply(origin(BASE, "b1", null, "q")).reason, "bad_origin");
  const g = createFleet([{ network: BASE, start: START, maxRewind: 1 }]); for (const m of [...line(BASE, "b", 101, 1, "g100"), HEAD(BASE, "b101")]) g.apply(m); assert.equal(g.supports(BASE, "b101").reason, "parent_block_unknown"); g.apply(origin(BASE, "b101", 101, "a101")); assert.equal(g.supports(BASE, "b101").reason, "parent_chain_not_configured");
  f.apply(FIN(ETH, 101, "zz")); assert.equal(f.supports(BASE, "b101").reason, "parent_projection_halted");
});
test("property: networks can be interleaved and restarted in any way with the same result", () => {
  for (let i = 0; i < 150; i++) {
    const r = prng(900 + i), nets = [ETH, BASE, ARB, BTC], tapes = nets.map((n) => tape(r, n)), alone = nets.map((n, k) => { const x = three(); for (const m of tapes[k]) x.apply(m); return JSON.stringify([x.status()[n], x.projection(n), x.snapshot(n)]); });
    let f = three(); const queue = tapes.map((t) => [...t]);
    while (queue.some((q) => q.length)) { const q = r.pick(queue.filter((x) => x.length)); f.apply(q.shift()); if (r.bool(0.05)) { const { saved, expected } = JSON.parse(JSON.stringify(f.checkpoint())); f = restoreFleet(saved, { expected }); } }
    assert.deepEqual(nets.map((n) => JSON.stringify([f.status()[n], f.projection(n), f.snapshot(n)])), alone);
  }
  const { saved, expected } = three().checkpoint(); assert.throws(() => restoreFleet({ ...saved, origins: [] }, { expected }), code("checkpoint_digest_mismatch")); assert.throws(() => restoreFleet(saved, { expected: { ...expected, [ETH]: "0" } }), code("checkpoint_digest_mismatch"));
});
// ---- gaps found by the mutation run -----------------------------------------
test("fleet: every refusal says so, and a repeated origin is fine", () => {
  const f = three(), o = (net, hash, position, h) => ({ network: net, op: "origin", block_hash: hash, origin: { position, hash: h } }); assert.equal(f.apply(o(BASE, "b", 5, "x")).accepted, true); assert.equal(f.apply(o(BASE, "b", 5, "x")).accepted, true, "the same again");
  for (const m of [o(BASE, "b", 6, "x"), o(BASE, "b", 5, "y"), o(ETH, "a", 5, "x"), o(BASE, "c", 1.5, "x"), o(BASE, "c", 5, ""), { ...o(BASE, "c", 5, "x"), origin: undefined }, HEAD(BTC, "x")]) assert.equal(f.apply(m).accepted, false, JSON.stringify(m));
  assert.equal(f.supports(BASE, "none").supported, false); assert.notEqual(f.supports(BASE, "none").reason, "parent_block_unknown", "the layer's own reason comes first"); for (const m of [...line(ETH, "a", 101, 1, "g100"), HEAD(ETH, "a101")]) f.apply(m); assert.deepEqual(f.supports(ETH, "a101"), { supported: true, finality: "observed" });
});
test("completeness: arguments, input order, and each kind of absence alone", () => {
  const h = (position) => ({ position, hash: `h${position}`, parent: `h${position - 1}` }), c = (o) => completeness({ network: ETH, from: 1, to: 3, headers: [h(3), h(1), h(2)], bodies: ["h1", "h2", "h3"], ...o }); assert.equal(c({}).state, "complete"); assert.equal(c({ from: 2, to: 2 }).state, "complete", "one position is a range");
  for (const o of [{ from: -1 }, { to: 2.5 }, { retained_from: -1 }, { from: 4 }]) assert.throws(() => c(o), /bad_range/, JSON.stringify(o)); assert.equal(c({ to: 4 }).state, "gap"); assert.equal(c({ bodies: ["h1", "h2"] }).state, "gap"); assert.equal(c({ to: 4, bodies: ["h1", "h2"] }).state, "gap", "one missing and one without its body do not cancel out");
  const cut = c({ headers: [{ ...h(3), parent: "x" }, h(1), { ...h(2), parent: "y" }] }); assert.deepEqual(cut.broken.map((b) => b.position), [2, 3], "in order of position");
});
test("indexer: rows outside the range or on an unknown position are not judged, and the last indexed block is", () => {
  const e = { tx_index: 0, log_index: 0, value: "1" }, blocks = [{ position: 5, hash: "a", events: [e] }, { position: 7, hash: "b", events: [e] }], row = (position, block_hash, o = {}) => ({ ...e, position, block_hash, ...o }), all = [row(5, "a"), row(7, "b")], c = (rows, indexed_to = 7) => compareIndexer({ network: ETH, blocks, rows, indexed_to, fields: ["value"] });
  for (const p of [4, 6, 8]) { const r = c([...all, row(p, "z")]); assert.deepEqual([r.unjudged, r.orphaned.length, r.state], [1, 0, "consistent"], `position ${p}`); } assert.equal(c([row(5, "a")]).missing.length, 1, "the block at the watermark has to be there"); assert.equal(c([row(5, "a")], 6).missing.length, 0);
  const two = c([row(5, "a"), row(5, "a"), row(7, "z")]); assert.deepEqual([two.repeated.length, two.orphaned.length, two.missing.length, two.state], [1, 1, 1, "inconsistent"]); assert.equal(c([...all, row(5, "q")]).state, "inconsistent"); assert.equal(c([...all, all[0], row(5, "a", { tx_index: 9 })]).state, "inconsistent"); assert.equal(c([row(5, "a", { value: "2" }), row(7, "b", { value: "3" })]).altered.length, 2);
});
test("providers: position zero is a position, malformed ones are refused, and conflicts are in order", () => {
  assert.equal(compareProviders([{ provider: "p", upstream: "u", network: ETH, headers: [], head: { position: 0, hash: "a" }, finalized: null }, { provider: "q", upstream: "v", network: ETH, headers: [], head: { position: 0, hash: "a" }, finalized: null }], { network: ETH, minIndependent: 2 }).verdict, "agree");
  for (const bad of [{ head: { position: -1, hash: "a" } }, { head: { position: 1.5, hash: "a" } }, { head: { position: 1, hash: "" } }, { provider: "" }, { provider: 7 }, { headers: [{ position: 1, hash: "" }] }, { headers: [{ position: 1, hash: 7 }] }, { headers: [{ position: -1, hash: "a" }] }]) assert.throws(() => cmp({ ...rep("p", "u", ["a"]), ...bad }), TypeError, JSON.stringify(bad));
  const h = (hash, ps) => ps.map((position) => ({ position, hash: `${hash}${position}` })), r = cmp({ ...rep("p", "u", ["a"]), headers: h("x", [103, 99, 101]) }, { ...rep("q", "v", ["a"]), headers: h("y", [101, 103, 99]) }); assert.deepEqual(r.conflicts.map((c) => c.position), [99, 101, 103]); assert.equal(r.agreed_to, null, "nothing is agreed below the first conflict");
});
test("indexer: two kinds of error never cancel each other out", () => {
  const e = (tx_index) => ({ tx_index, log_index: 0, value: "1" }), blocks = [{ position: 5, hash: "a", events: [e(0), e(1), e(2)] }], row = (x, o = {}) => ({ ...x, position: 5, block_hash: "a", ...o }), all = [0, 1, 2].map((i) => row(e(i))), kinds = { missing: (x) => x.filter((r) => r.tx_index !== 2), orphaned: (x) => [...x, row(e(0), { block_hash: "z" })], invented: (x) => [...x, row(e(9))], altered: (x) => [{ ...x[0], value: "7" }, ...x.slice(1)], repeated: (x) => [...x.slice(0, 2), x[1], ...x.slice(2)] };
  for (const [a, f] of Object.entries(kinds)) for (const [b, g] of Object.entries(kinds)) if (a < b) { const r = compareIndexer({ network: ETH, blocks, rows: g(f(all)), indexed_to: 5, fields: ["value"] }); assert.equal(r.state, "inconsistent", `${a} and ${b}`); }
});
test("proof of work: when several waiting branches link at once, the one learned first wins a tie", () => {
  const W = (hash, position, parent, work) => H(BTC, hash, position, parent, { work }), tip = (order) => { const r = createReplay({ network: BTC, start: START, maxRewind: 9 }); order.forEach(r.apply); return r.snapshot().tip; };
  const x = W("x", 101, "g100", 1), y = W("y", 102, "x", 1), z = W("z", 103, "y", 1), w = W("w", 102, "x", 2); // z and w both end with a total of 3
  assert.equal(tip([z, y, w, x]), "z"); assert.equal(tip([w, z, y, x]), "w"); assert.equal(tip([y, z, w, x]), "z"); assert.equal(tip([x, w, y, z]), "w", "an equal total does not move the tip"); assert.equal(tip([w, y, z, W("v", 103, "w", 1), x]), "v", "more work wins, however late");
});
