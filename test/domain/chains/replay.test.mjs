import test from "node:test";
import assert from "node:assert/strict";
import { createReplay, classifySlots, ReplayError } from "../../../src/domain/chains/replay.mjs";
import { forAll } from "../../../src/domain/replay/lib/prng.mjs";

const ETH = "eip155:1", BTC = "bip122:000000000019d6689c085ae165831e93", SOL = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp";
const START = { position: 100, hash: "g100" };
const H = (hash, position, parent, x = {}) => ({ network: ETH, op: "header", hash, position, parent, ...x });
const L = (block_hash, ...ds) => ({ network: ETH, op: "logs", block_hash, total: ds.length, items: ds.map(([account, delta], ordinal) => ({ ordinal, account, delta: String(delta) })) });
const HEAD = (hash) => ({ network: ETH, op: "head", hash });
const FIN = (position, hash) => ({ network: ETH, op: "finalized", position, hash });
const run = (tape, o = {}) => { const r = createReplay({ network: ETH, start: START, maxRewind: 64, ...o }); tape.forEach(r.apply); return r; };
const line = (tag, from, n, parent, delta = 1) => { const out = []; for (let i = 0; i < n; i++) { const h = `${tag}${from + i}`; out.push(H(h, from + i, parent), L(h, ["acct", delta])); parent = h; } return out; };

test("fork: rewinds to the common ancestor, replaces economics and keeps the orphans", () => {
  const r = run([...line("a", 101, 5, "g100"), HEAD("a105"), ...line("b", 104, 3, "a103", 10), HEAD("b106")]);
  assert.equal(r.status().state, "ok");
  assert.equal(r.projection().balances.acct, "33"); // a101-a103 at 1, b104-b106 at 10
  assert.deepEqual(r.snapshot().orphans, ["a104", "a105"]);
  assert.deepEqual(r.supports("a104"), { supported: false, reason: "orphaned" });
  assert.deepEqual(r.supports("b104"), { supported: true, finality: "observed" });
  assert.deepEqual(r.snapshot().incidents, [{ kind: "reorg", ancestor: 103, orphaned: ["a104", "a105"], replaced_by: ["b104", "b105", "b106"] }]);
});
test("a branch that becomes canonical again is no longer orphaned", () => {
  const r = run([...line("a", 101, 2, "g100"), HEAD("a102"), ...line("b", 102, 1, "a101"), HEAD("b102"), HEAD("a102")]);
  assert.deepEqual(r.snapshot().orphans, ["b102"]); assert.equal(r.supports("a102").supported, true);
});
test("finalized history cannot be rewound: the projection halts and stays halted", () => {
  const r = run([...line("a", 101, 5, "g100"), HEAD("a105"), FIN(103, "a103"), ...line("b", 103, 4, "a102"), HEAD("b106")]);
  assert.equal(r.status().state, "halted"); assert.equal(r.status().reason, "finalized_conflict");
  assert.equal(r.projection().served, false); assert.equal(r.supports("a101").reason, "projection_halted");
  r.apply(HEAD("a105")); assert.equal(r.status().state, "halted");
});
test("a rewind that stops exactly at the finalized block is allowed", () => {
  const r = run([...line("a", 101, 5, "g100"), HEAD("a105"), FIN(103, "a103"), ...line("b", 104, 1, "a103"), HEAD("b104")]);
  assert.equal(r.status().state, "ok");
});
test("two different finalized hashes at one height halt", () => {
  assert.equal(run([...line("a", 101, 3, "g100"), HEAD("a103"), FIN(103, "a103"), FIN(103, "x103")]).status().reason, "finalized_disagreement");
  assert.equal(run([...line("a", 101, 3, "g100"), HEAD("a103"), FIN(103, "a103"), FIN(102, "x102")]).status().reason, "finalized_disagreement");
  assert.equal(run([...line("a", 101, 3, "g100"), HEAD("a103"), FIN(102, "a103")]).status().reason, "finalized_disagreement");
});
test("a finality mark on another branch moves the path; a mark for an unseen header waits", () => {
  const r = run([...line("a", 101, 3, "g100"), HEAD("a103"), ...line("b", 102, 1, "a101"), FIN(102, "b102")]);
  assert.equal(r.canonicalAt(102), "b102"); assert.equal(r.snapshot().finalized.hash, "b102");
  const w = run([...line("a", 101, 1, "g100"), HEAD("a101"), FIN(102, "a102")]);
  assert.deepEqual(w.status(), { state: "gap", missing_header: "a102", served_to: 101 });
  line("a", 102, 1, "a101").forEach(w.apply);
  assert.equal(w.snapshot().finalized.position, 102); assert.equal(w.status().state, "ok");
});
test("missing header or log set is a gap, never an empty block", () => {
  const all = [...line("a", 101, 4, "g100"), HEAD("a104")];
  const noHeader = run(all.filter((m) => !(m.op === "header" && m.hash === "a102")));
  assert.deepEqual(noHeader.status(), { state: "gap", missing_header: "a102", served_to: 100 });
  const noLogs = run(all.filter((m) => !(m.op === "logs" && m.block_hash === "a103")));
  assert.equal(noLogs.status().missing_logs, "a103"); assert.equal(noLogs.projection().balances.acct, "2"); assert.equal(noLogs.projection().complete, false);
  assert.equal(noLogs.supports("a103").reason, "logs_incomplete");
  const short = run([H("a101", 101, "g100"), HEAD("a101"), { ...L("a101", ["acct", 1], ["acct", 1]), total: 3 }]);
  assert.equal(short.status().missing_logs, "a101"); assert.equal(short.snapshot().incidents[0].kind, "incomplete_logs");
  const holed = L("a101", ["acct", 1], ["acct", 1]); holed.items[1].ordinal = 2;
  assert.equal(run([H("a101", 101, "g100"), HEAD("a101"), holed]).snapshot().incidents[0].kind, "incomplete_logs");
});
test("a log stream without headers supports nothing", () => {
  const r = run([L("a101", ["acct", 1]), L("a102", ["acct", 1])]);
  assert.deepEqual(r.supports("a101"), { supported: false, reason: "stream_only_no_header" });
  assert.deepEqual(r.projection().balances, {});
});
test("replayed messages add nothing; a different log set for one block halts", () => {
  const tape = [...line("a", 101, 3, "g100"), HEAD("a103")];
  assert.equal(run([...tape, ...tape, ...tape]).projection().digest, run(tape).projection().digest);
  assert.equal(run([...tape, L("a102", ["acct", 2])]).status().reason, "log_set_disagreement");
});
test("deep forks: the limit is inclusive, and a branch below the start is an unknown ancestor", () => {
  const tape = [...line("a", 101, 10, "g100"), HEAD("a110"), ...line("b", 103, 9, "a102"), HEAD("b111")]; // orphans 8
  assert.equal(run(tape, { maxRewind: 8 }).status().state, "ok");
  const deep = run(tape, { maxRewind: 7 }).status(); assert.equal(deep.reason, "rewind_too_deep"); assert.equal(deep.depth, 8);
  assert.equal(run([H("x101", 101, "other100"), HEAD("x101")]).status().reason, "unknown_ancestor");
});
test("malformed or foreign messages are refused", () => {
  const code = (tape, c) => assert.throws(() => run(tape), (e) => e instanceof ReplayError && e.code === c, c);
  code([{ ...H("a101", 101, "g100"), network: "eip155:10" }], "wrong_chain");
  code([H("a101", 101, "g100"), H("a101", 101, "zzz")], "header_contradiction");
  code([H("a101", 101, "g100", { parent_position: 99 })], "height_not_contiguous");
  code([H("a105", 105, "g100")], "parent_position_mismatch");
  code([{ network: ETH, op: "mempool" }], "unknown_message");
  assert.throws(() => createReplay({ network: "eip155:999999", start: START, maxRewind: 1 }), (e) => e.code === "unsupported_network");
  assert.throws(() => createReplay({ network: ETH, start: START }), (e) => e.code === "max_rewind_required");
});
test("Bitcoin: most work wins over most blocks, ties keep the first seen, and no block is marked final", () => {
  const b = (hash, position, parent, work) => ({ network: BTC, op: "header", hash, position, parent, work });
  const r = createReplay({ network: BTC, start: START, maxRewind: 10 });
  [b("a1", 101, "g100", 10), b("a2", 102, "a1", 10), b("a3", 103, "a2", 10)].forEach(r.apply);
  r.apply(b("b1", 101, "g100", 15)); assert.equal(r.canonicalAt(101), "a1");
  r.apply(b("b2", 102, "b1", 15)); assert.equal(r.canonicalAt(102), "a2", "equal work keeps the first seen");
  r.apply(b("b3", 103, "b2", 1)); assert.equal(r.canonicalAt(103), "b3");
  const s = createReplay({ network: BTC, start: START, maxRewind: 10 });
  [b("a1", 101, "g100", 10), b("a2", 102, "a1", 10), b("b1", 101, "g100", 25)].forEach(s.apply);
  assert.equal(s.canonicalAt(101), "b1"); assert.equal(s.canonicalAt(102), null, "shorter but heavier");
  assert.throws(() => s.apply({ network: BTC, op: "finalized", position: 101, hash: "b1" }), (e) => e.code === "no_protocol_finality");
  assert.throws(() => s.apply({ network: BTC, op: "head", hash: "b1" }), (e) => e.code === "head_is_selected_by_work");
  assert.throws(() => s.apply(b("c1", 101, "g100")), (e) => e.code === "work_required");
});
test("Solana: skipped slots are proven by parent links; an unlinked slot is a gap", () => {
  const h = (hash, position, parent, parent_position) => ({ network: SOL, op: "header", hash, position, parent, parent_position });
  const r = createReplay({ network: SOL, start: START, maxRewind: 10 });
  [h("s101", 101, "g100", 100), h("s104", 104, "s101", 101), { network: SOL, op: "head", hash: "s104" }].forEach(r.apply);
  assert.equal(r.canonicalAt(104), "s104"); assert.equal(r.canonicalAt(102), null);
  assert.throws(() => r.apply({ network: SOL, op: "header", hash: "s105", position: 105, parent: "s104" }), (e) => e.code === "slot_parent_required");
  assert.deepEqual(classifySlots([{ slot: 101, parent_slot: 100 }, { slot: 104, parent_slot: 101 }, { slot: 107, parent_slot: 106 }], 101, 108),
    { 101: "block", 102: "skipped", 103: "skipped", 104: "block", 105: "unknown", 106: "gap", 107: "block", 108: "unknown" });
});

// Independent oracle: walk parents from the head over the raw tape and fold.
function oracle(tape, head) {
  const hs = new Map(), ls = new Map();
  for (const m of tape) { if (m.op === "header") hs.set(m.hash, m); if (m.op === "logs") ls.set(m.block_hash, m); }
  const bal = {};
  for (let h = head; h !== START.hash; h = hs.get(h).parent) for (const x of ls.get(h).items) bal[x.account] = (bal[x.account] ?? 0n) + BigInt(x.delta);
  return Object.fromEntries(Object.keys(bal).sort().map((k) => [k, bal[k].toString()]));
}
test("property: any arrival order of headers and logs gives the balances of the final branch", () => {
  forAll({ seed: 21, runs: 400, gen: (r) => {
    const blocks = [{ hash: START.hash, position: START.position }], msgs = [];
    for (let i = 0; i < r.int(1, 25); i++) {
      const p = r.bool(0.75) ? blocks.at(-1) : r.pick(blocks), b = { hash: `h${i}`, position: p.position + 1 };
      blocks.push(b); msgs.push(H(b.hash, b.position, p.hash), L(b.hash, ...Array.from({ length: r.int(0, 3) }, () => [r.pick(["x", "y", "z"]), r.int(-5, 5)])));
    }
    const heads = Array.from({ length: r.int(0, 3) }, () => HEAD(r.pick(blocks.slice(1)).hash)), last = r.pick(blocks.slice(1)).hash;
    const mixed = r.shuffle([...msgs, ...heads, r.pick(msgs), r.pick(msgs)]);
    return { tape: [...mixed, HEAD(last)], last };
  }, prop: ({ tape, last }) => {
    const r = run(tape); assert.equal(r.status().state, "ok");
    assert.deepEqual(r.projection().balances, oracle(tape, last));
    for (const m of tape) if (m.op === "header") { const s = r.supports(m.hash); assert.equal(s.supported, r.canonicalAt(m.position) === m.hash); }
  } });
});
test("property: dropping any one needed message never yields a complete projection", () => {
  const tape = [...line("a", 101, 8, "g100"), HEAD("a108")];
  for (let i = 0; i < tape.length - 1; i++) { const r = run(tape.filter((_, k) => k !== i)); assert.equal(r.status().state, "gap", `message ${i}`); assert.equal(r.projection().complete, false); }
});
test("a replacement at the same height is a reorg, and a conflict once that block is final", () => {
  const net = "eip155:1", mk = () => { const e = createReplay({ network: net, start: { position: 100, hash: "a100" }, maxRewind: 10 }), h = (position, hash, parent) => e.apply({ op: "header", network: net, position, hash, parent }); h(101, "a101", "a100"); h(102, "a102", "a101"); h(102, "b102", "a101"); e.apply({ op: "head", network: net, hash: "a102" }); return e; };
  const a = mk(); a.apply({ op: "head", network: net, hash: "b102" }); assert.equal(a.canonicalAt(102)?.hash ?? a.canonicalAt(102), "b102"); assert.notEqual(a.status().state, "halted");
  const b = mk(); b.apply({ op: "finalized", network: net, position: 102, hash: "a102" }); b.apply({ op: "head", network: net, hash: "b102" }); assert.equal(b.status().reason, "finalized_conflict");
});

// ---- regressions from the independent review -------------------------------
test("a repeated tape with an old head and a finality mark changes nothing", () => {
  const tape = [...line("a", 101, 5, "g100"), HEAD("a102"), HEAD("a105"), FIN(103, "a103")], once = run(tape), more = run([...tape, ...tape, HEAD("a102")]);
  assert.equal(more.status().state, "ok"); assert.equal(more.projection().digest, once.projection().digest); assert.deepEqual(more.snapshot().orphans, []);
  const fork = [...line("a", 101, 5, "g100"), HEAD("a105"), ...line("b", 104, 3, "a103"), HEAD("b106"), FIN(105, "b105")]; assert.equal(run([...fork, ...fork]).status().state, "ok"); assert.equal(run([...fork, ...fork]).projection().digest, run(fork).projection().digest);
});
test("a head that moves back removes blocks without calling them orphans", () => { const r = run([...line("a", 101, 5, "g100"), HEAD("a105"), HEAD("a103")]); assert.equal(r.projection().balances.acct, "3"); assert.deepEqual(r.snapshot().orphans, []); assert.equal(r.supports("a104").reason, "not_linked_to_canonical_chain"); assert.equal(r.snapshot().incidents[0].kind, "head_moved_back"); });
test("property: numbered heads make the whole tape order-free", () => {
  forAll({ seed: 23, runs: 300, gen: (r) => {
    const blocks = [{ hash: START.hash, position: START.position }], msgs = []; for (let i = 0; i < r.int(2, 15); i++) { const p = r.pick(blocks), b = { hash: `h${i}`, position: p.position + 1 }; blocks.push(b); msgs.push(H(b.hash, b.position, p.hash), L(b.hash, ["x", r.int(-5, 5)])); }
    const heads = Array.from({ length: 4 }, (_, seq) => ({ ...HEAD(r.pick(blocks.slice(1)).hash), seq })); return { tape: r.shuffle([...msgs, ...heads, ...heads]), last: heads[3].hash };
  }, prop: ({ tape, last }) => { const r = run(tape); assert.equal(r.status().state, "ok"); assert.equal(r.projection().tip.hash, last); assert.deepEqual(r.projection().balances, oracle(tape, last)); } });
  assert.throws(() => run([{ ...HEAD("g100"), seq: 1.5 }]), (e) => e.code === "bad_head_seq");
});
test("an unresolved head or finality mark withdraws support above finality", () => {
  const gap = run([...line("a", 101, 5, "g100"), HEAD("a105"), FIN(102, "a102"), H("b105", 105, "b104"), H("b106", 106, "b105"), HEAD("b106")]); assert.equal(gap.status().state, "gap"); assert.deepEqual(gap.supports("a105"), { supported: false, reason: "canonical_head_unresolved" }); assert.equal(gap.supports("a102").supported, true);
  const mark = run([...line("a", 101, 4, "g100"), HEAD("a104"), FIN(101, "a101"), FIN(103, "x103")]); assert.deepEqual(mark.supports("a103"), { supported: false, reason: "finality_unresolved" }); assert.equal(mark.supports("a101").supported, true); assert.equal(mark.projection().tip.position, 101); assert.equal(mark.projection().complete, false);
});
test("contiguity is checked in both arrival orders, and a refused header leaves nothing behind", () => {
  for (const t of [[H("c", 105, "p"), H("p", 101, "g100")], [H("p", 101, "g100"), H("c", 105, "p")], [H("c", 105, "p"), H("d", 103, "p")]]) assert.throws(() => run(t), (e) => e.code === "parent_position_mismatch");
  const b = (hash, position, parent, work) => ({ network: BTC, op: "header", hash, position, parent, work }), r = createReplay({ network: BTC, start: START, maxRewind: 5 }); assert.throws(() => r.apply(b("b1", 101, "g100")), (e) => e.code === "work_required"); r.apply(b("b1", 101, "g100", 5)); r.apply(b("b2", 102, "b1", 5)); assert.equal(r.canonicalAt(102), "b2");
  const s = run([{ ...L("g100", ["acct", 7]) }, ...line("a", 101, 1, "g100"), HEAD("a101")]); assert.equal(s.status().state, "ok"); assert.equal(s.projection().balances.acct, "1");
});
// ---- second review: finality marks against heads ---------------------------
test("property: numbered heads and finality marks in any order end at the same place", () => {
  const seen = { extends: 0, ruledOut: 0 };
  forAll({ seed: 24, runs: 1500, gen: (r) => {
    const by = new Map([[START.hash, { ...START, parent: null }]]), msgs = []; for (let i = 0; i < r.int(3, 14); i++) { const p = r.bool(0.7) ? [...by.values()].at(-1) : r.pick([...by.values()]), b = { hash: `h${i}`, position: p.position + 1, parent: p.hash }; by.set(b.hash, b); msgs.push(H(b.hash, b.position, p.hash), L(b.hash, ["x", r.int(-5, 5)])); }
    const real = [...by.values()].slice(1), final = r.pick(real), up = (h) => { const o = []; for (let x = by.get(h); x; x = by.get(x.parent)) o.push(x.hash); return o; }, marks = up(final.hash).slice(0, -1).filter(() => r.bool()).map((h) => FIN(by.get(h).position, h));
    const heads = [0, 1].map((seq) => ({ ...HEAD(r.pick(real).hash), seq })), last = heads[1].hash, on = up(last).includes(final.hash);
    const clash = heads.some((h) => !up(h.hash).includes(final.hash) && !up(final.hash).includes(h.hash));
    return { clash, tape: r.shuffle([...msgs, FIN(final.position, final.hash), ...marks, ...heads, r.pick(heads), r.pick(msgs)]), last, final: final.hash, on };
  }, prop: ({ tape, last, final, on, clash }) => {
    const r = run(tape), st = r.status(); if (st.state === "halted") return (clash && st.reason === "finalized_conflict") || "a consistent tape halted"; // only a head that contradicts finality may halt it
    assert.equal(st.state, "ok"); seen[on ? "extends" : "ruledOut"]++; const end = on ? last : final; assert.equal(r.projection().tip.hash, end); assert.deepEqual(r.projection().balances, oracle(tape, end));
  } });
  assert.ok(seen.extends > 200 && seen.ruledOut > 100, JSON.stringify(seen));
});
test("a finality mark keeps a newer head that is still unresolved", () => { const r = run([...line("a", 101, 3, "g100"), { ...HEAD("a105"), seq: 1 }, FIN(103, "a103")]); assert.equal(r.status().state, "gap"); line("a", 104, 2, "a103").forEach(r.apply); assert.equal(r.status().state, "ok"); assert.equal(r.projection().tip.position, 105); });
test("an unresolved head does not hide disputed blocks", () => {
  const r = run([...line("b", 101, 2, "g100", 10), HEAD("b102"), FIN(102, "a102")]); assert.equal(r.projection().tip.position, 100); r.apply(HEAD("c105")); assert.equal(r.projection().tip.position, 100); assert.deepEqual(r.projection().balances, {}); assert.equal(r.status().served_to, 100);
  const above = run([...line("a", 101, 1, "g100"), HEAD("a101"), FIN(103, "x103")]); assert.equal(above.supports("a101").reason, "finality_unresolved");
});
test("a repeated head that finality ruled out is ignored even before its header arrives; a new one halts", () => {
  const b = line("b", 101, 2, "g100"), a = line("a", 101, 2, "g100"); assert.equal(run([...a, HEAD("b102"), HEAD("a102"), FIN(102, "a102"), HEAD("b102"), ...b]).status().state, "ok"); assert.equal(run([...a, HEAD("a102"), FIN(102, "a102"), HEAD("b102"), ...b]).status().reason, "finalized_conflict");
  assert.throws(() => run([...a, { ...HEAD("a101"), seq: 3 }, { ...HEAD("a102"), seq: 3 }]), (e) => e.code === "head_seq_conflict");
});
// ---- gaps found by the mutation run -----------------------------------------
test("incident and statistic records state what happened", () => {
  const r = run([...line("a", 101, 5, "g100"), HEAD("a105"), ...line("b", 105, 1, "a104"), HEAD("b105"), HEAD("a105"), ...line("c", 104, 2, "a103"), HEAD("c105")]); assert.deepEqual([r.snapshot().stats.rewinds, r.snapshot().stats.max_rewind_seen], [3, 2]);
  assert.equal(run([...line("a", 101, 3, "g100"), HEAD("a103"), FIN(103, "a103"), HEAD("a101")]).snapshot().stats.ignored_heads, 1);
  assert.equal(run([...line("a", 101, 3, "g100"), HEAD("a103"), FIN(102, "a102"), HEAD("a102")]).projection().tip.position, 102, "a head at the finalized block itself is not old news");
});
test("projection up to finality: complete only when finalized blocks are complete", () => {
  const tape = [...line("a", 101, 4, "g100"), HEAD("a104"), FIN(102, "a102")], r = run(tape), p = r.projection({ through: "finalized" }); assert.equal(p.tip.position, 102); assert.equal(p.balances.acct, "2"); assert.equal(p.complete, true); assert.equal(p.served, true); assert.equal(r.projection().complete, true); assert.equal(r.supports("a102").finality, "finalized"); assert.equal(r.supports("a103").finality, "observed");
  const gap = run(tape.filter((m) => !(m.op === "logs" && m.block_hash === "a104"))); assert.equal(gap.projection({ through: "finalized" }).complete, true); assert.equal(gap.projection().complete, false); assert.equal(gap.supports("a104").supported, false);
  const early = run(tape.filter((m) => !(m.op === "logs" && m.block_hash === "a102"))); assert.equal(early.projection({ through: "finalized" }).complete, false); assert.equal(early.projection({ through: "finalized" }).tip.position, 101);
  const halted = run([...tape, FIN(101, "zz")]); assert.deepEqual(halted.supports("a101"), { supported: false, reason: "projection_halted" }); assert.equal(run([...line("a", 101, 1, "g100"), FIN(99, "z")]).status().state === "halted", false, "a mark below the start says nothing about our chain"); assert.equal(run([FIN(100, "zz")]).status().reason, "finalized_disagreement");
});
test("log order in the message does not matter, and balances are listed by account", () => { const m = L("a101", ["z", 1], ["b", 2], ["a", 3]), r = run([H("a101", 101, "g100"), HEAD("a101"), { ...m, items: [...m.items].reverse() }]); assert.equal(r.status().state, "ok"); assert.deepEqual(Object.keys(r.projection().balances), ["a", "b", "z"]); });
test("position rules: a stated parent height must fit, a slot parent must be earlier, and a zero rewind limit is allowed", () => {
  assert.equal(run([H("a101", 101, "g100", { parent_position: 100 }), HEAD("a101")]).canonicalAt(101), "a101"); const s = (parent_position) => createReplay({ network: SOL, start: START, maxRewind: 0 }).apply({ network: SOL, op: "header", hash: "s", position: 101, parent: "p", parent_position }); for (const p of [101, 102, 1.5, undefined]) assert.throws(() => s(p), (e) => e.code === "slot_parent_required"); assert.doesNotThrow(() => s(99));
  assert.equal(run([...line("a", 101, 2, "g100"), HEAD("a102"), ...line("b", 102, 1, "a101"), HEAD("b102")], { maxRewind: 0 }).status().reason, "rewind_too_deep"); assert.throws(() => run([], { maxRewind: -1 }), (e) => e.code === "max_rewind_required");
});
test("Bitcoin: headers that arrive child first are weighed once linked", () => { const b = (hash, position, parent, work) => ({ network: BTC, op: "header", hash, position, parent, work }), r = createReplay({ network: BTC, start: START, maxRewind: 9 }); [b("c4", 104, "c3", 1), b("c3", 103, "c2", 1), b("c2", 102, "c1", 1), b("c1", 101, "g100", 1)].forEach(r.apply); assert.equal(r.canonicalAt(104), "c4"); });
test("slot classes at the edges of the range", () => { assert.deepEqual(classifySlots([{ slot: 101, parent_slot: 99 }, { slot: 105, parent_slot: 103 }], 100, 103), { 100: "skipped", 101: "block", 102: "unknown", 103: "gap" }); assert.deepEqual(classifySlots([{ slot: 103, parent_slot: 100 }], 100, 102), { 100: "gap", 101: "skipped", 102: "skipped" }); });
// ---- gaps found by the mutation run -----------------------------------------
test("a repeated head that finality ruled out moves nothing, with or without a sequence number", () => {
  const S = (hash, seq) => ({ ...HEAD(hash), seq }), base = [...line("a", 101, 5, "g100"), ...line("b", 103, 2, "a102")];
  const r = run([...base, HEAD("b104"), HEAD("a105"), FIN(103, "a103"), HEAD("b104")]); assert.deepEqual([r.status().state, r.projection().tip.hash], ["ok", "a105"]);
  const q = run([...base, S("b104", 5), FIN(103, "a103"), S("b104", 5)]); assert.deepEqual([q.status().state, q.projection().tip.hash], ["ok", "a103"]);
});
test("a head announced before its blocks, and then ruled out, falls back to the finalized block", () => {
  const r = run([...line("a", 101, 5, "g100"), HEAD("a105"), HEAD("b104"), FIN(103, "a103"), ...line("b", 103, 2, "a102")]); assert.deepEqual([r.status().state, r.projection().tip.hash], ["ok", "a103"]);
});
test("finality marks that arrive highest first are settled lowest first", () => { for (const marks of [[104, 102, 103], [103, 104, 102], [102, 103, 104]]) { const r = run([...marks.map((p) => FIN(p, `a${p}`)), ...line("a", 101, 2, "g100"), HEAD("a102")]); assert.equal(r.projection({ through: "finalized" }).tip.hash, "a102", marks.join()); } });
