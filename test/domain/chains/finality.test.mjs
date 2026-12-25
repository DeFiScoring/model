import test from "node:test";
import assert from "node:assert/strict";
import { NETWORKS, network, regimeAt } from "../../../src/domain/chains/profiles.mjs";
import { finalityOf } from "../../../src/domain/chains/finality.mjs";
import { SOURCE_CLASSES, CRITERIA, monthlyCost } from "../../../src/domain/chains/infrastructure.mjs";

const at = (p) => (p >= 0 && p <= 200 ? `h${p}` : null);
const B = (position, x = {}) => ({ position, hash: `h${position}`, ...x }), R = B;
const is = (net, block, ev, status, reason) => { const f = finalityOf(net, block, ev, at); assert.equal(f.status, status, f.reason); if (reason) assert.equal(f.reason, reason); return f; };
const [ETH, OP, ARB, BASE, POL, AVA, BSC] = [1, 10, 42161, 8453, 137, 43114, 56].map((n) => `eip155:${n}`);
const BTC = "bip122:000000000019d6689c085ae165831e93", SOL = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp";

test("nine networks, each research-only, with product decisions unchanged and sources pinned", () => {
  assert.equal(Object.keys(NETWORKS).length, 9);
  for (const [id, n] of Object.entries(NETWORKS)) {
    assert.equal(n.dsi_admission, "research_only");
    assert.equal(n.product_admission.decision, id === ETH ? "candidate-only" : "blocked");
    for (const s of n.sources) assert.match(s.commit, /^[0-9a-f]{40}$/);
    assert.ok(n.traps.length && n.sources.length);
  }
  assert.equal(network("eip155:250").replay, "unsupported"); assert.equal(network("constructor").replay, "unsupported");
  assert.equal(finalityOf("eip155:250", B(1), {}, at).reason, "unsupported_network");
});
test("an orphan or an unheld position is never upgraded by finality evidence", () => {
  assert.equal(finalityOf(ETH, { position: 5, hash: "x" }, { finalized: R(100) }, at).status, "orphaned");
  assert.equal(finalityOf(ETH, { position: 500, hash: "h500" }, { finalized: R(100) }, at).status, "unknown");
});
test("Ethereum", () => {
  is(ETH, B(100), { finalized: R(100) }, "finalized"); is(ETH, B(101), { finalized: R(100), safe: R(101) }, "safe");
  is(ETH, B(102), { finalized: R(100), safe: R(101) }, "observed"); is(ETH, B(1), {}, "observed", "finalized_head_unavailable");
  is(ETH, B(1), { finalized: { position: 100, hash: "fork" } }, "unknown", "finalized_reference_not_on_held_chain");
});
test("L2: batch delay, L1 inclusion and L1 reorg", () => {
  const l1 = (fin, safe) => ({ canonicalAt: (p) => `L${p}`, finalized: { position: fin, hash: `L${fin}` }, safe: { position: safe, hash: `L${safe}` } });
  const batches = [{ first: 0, last: 50, last_hash: at(50), l1: { position: 10, hash: "L10" } }, { first: 51, last: 80, last_hash: at(80), l1: { position: 20, hash: "L20" } }];
  for (const n of [OP, ARB, BASE]) {
    is(n, B(50), { batches, l1: l1(10, 15) }, "finalized"); is(n, B(51), { batches, l1: l1(10, 20) }, "safe"); is(n, B(51), { batches, l1: l1(10, 19) }, "observed", "batch_posted_l1_not_safe");
    is(n, B(81), { batches, l1: l1(99, 99) }, "observed", "not_in_a_posted_batch"); is(n, B(50), { batches }, "unknown", "l1_view_unavailable");
    is(n, B(50), { batches: [{ ...batches[0], l1: { position: 10, hash: "reorged" } }], l1: l1(99, 99) }, "unknown", "batch_block_not_on_l1_canonical_chain");
    is(n, B(50), { batches: [{ ...batches[0], last_hash: "other" }], l1: l1(99, 99) }, "unknown", "batch_does_not_match_held_l2_chain"); is(n, B(50), { batches: [{ ...batches[0], last_hash: undefined }], l1: l1(99, 99) }, "unknown", "batch_hash_missing");
  }
});
test("Bitcoin: depth is policy, has no default and never reads as finalized", () => {
  is(BTC, B(100), { tip: R(200) }, "observed", "no_depth_policy");
  is(BTC, B(95), { tip: R(100), policy_depth: 6 }, "policy_depth"); is(BTC, B(96), { tip: R(100), policy_depth: 6 }, "observed", "below_policy_depth");
  is(BTC, B(96), { tip: R(101), policy_depth: 6 }, "policy_depth"); is(BTC, B(95), { tip: { position: 100, hash: "z" }, policy_depth: 6 }, "unknown");
  assert.throws(() => finalityOf(BTC, B(1), { tip: R(100), policy_depth: 0 }, at), TypeError);
});
test("Solana: the regime follows the epoch, and an unknown epoch is an error", () => {
  assert.equal(regimeAt(SOL, { epoch: 1063 }).id, "tower-bft"); assert.equal(regimeAt(SOL, { epoch: 1065 }).id, "alpenglow"); assert.throws(() => regimeAt(SOL, { epoch: 1064 }), /regime_needs_slot/); assert.equal(regimeAt(SOL, { epoch: 1064, position: 459_652_999 }).id, "tower-bft"); assert.equal(regimeAt(SOL, { epoch: 1064, position: 459_653_000 }).id, "alpenglow");
  assert.throws(() => regimeAt(SOL, {}), /regime_needs_epoch/);
  is(SOL, B(50, { epoch: 1063 }), { rooted: R(50) }, "finalized"); is(SOL, B(51, { epoch: 1063 }), { rooted: R(50), certificates: [{ ...R(60), round_one: 100, total_stake: 100 }] }, "observed");
  const cert = (a, b) => ({ certificates: [{ ...R(60), round_one: a, ...(b === undefined ? {} : { round_two: b }), total_stake: 100 }] }), n = B(60, { epoch: 1065 });
  is(SOL, n, cert(80), "finalized", "fast_certificate"); is(SOL, n, cert(79), "observed"); is(SOL, n, cert(60, 60), "finalized", "two_round_certificate"); is(SOL, n, cert(79, 59), "observed"); is(SOL, n, cert(59, 79), "observed");
  is(SOL, B(59, { epoch: 1065 }), cert(80), "finalized"); is(SOL, B(61, { epoch: 1065 }), cert(80), "observed");
  is(SOL, n, { certificates: [{ position: 60, hash: "fork", round_one: 100, total_stake: 100 }] }, "observed");
});
test("Polygon: a milestone needs two thirds and our hash", () => {
  const m = (p, x = {}) => ({ milestone: { ...R(p), voting_power: 2, total_power: 3, ...x } });
  is(POL, B(10), m(10), "finalized"); is(POL, B(11), m(10), "observed"); is(POL, B(10), m(10, { voting_power: 66, total_power: 100 }), "observed", "milestone_below_two_thirds");
  is(POL, B(10), m(10, { hash: "x" }), "unknown"); is(POL, B(10), {}, "observed", "no_milestone");
});
test("BNB: justified plus justified child; the fallback is labelled probabilistic", () => {
  const a = (...ps) => ({ attestations: ps.map((p) => ({ ...R(p), votes: 14, validators: 21 })) });
  is(BSC, B(10), a(10, 11), "finalized"); is(BSC, B(9), a(10, 11), "finalized"); is(BSC, B(11), a(10, 11), "observed", "justified_only"); is(BSC, B(10), a(10, 12), "observed");
  is(BSC, B(10), { attestations: [10, 11].map((p) => ({ ...R(p), votes: 13, validators: 21 })) }, "observed", "not_justified");
  assert.equal(is(BSC, B(10), { tip: R(100), policy_depth: 15 }, "policy_depth").basis, "fast_finality_absent");
});
test("Avalanche: acceptance is finality; since Helicon receipts and state root are separate", () => {
  const before = B(10, { time: "2026-09-22T14:59:59Z" }), after = B(10, { time: "2026-09-22T15:00:00Z" });
  assert.equal(is(AVA, before, { last_accepted: R(10) }, "finalized").receipts, "available");
  const f = is(AVA, after, { last_accepted: R(12), last_executed: R(10), last_settled: R(8) }, "finalized"); assert.equal(f.receipts, "available"); assert.equal(f.state_root, "pending");
  const g = is(AVA, after, { last_accepted: R(10), last_executed: R(9) }, "finalized"); assert.equal(g.receipts, "pending"); assert.equal(g.state_root, "unknown");
  is(AVA, B(11, { time: after.time }), { last_accepted: R(10) }, "observed", "not_accepted"); is(AVA, after, { finalized: R(20) }, "unknown", "last_accepted_unavailable");
  assert.throws(() => regimeAt(AVA, {}), /regime_needs_time/); assert.throws(() => regimeAt(AVA, { time: "garbage" }));
});
test("infrastructure: every class answers every criterion, and unknown cost stays unknown", () => {
  assert.deepEqual(Object.keys(SOURCE_CLASSES), ["rpc_service", "indexer", "full_node", "archive_node", "hybrid"]);
  for (const c of Object.values(SOURCE_CLASSES)) for (const k of CRITERIA) assert.ok(c[k].value && c[k].basis);
  assert.throws(() => monthlyCost({}, {}, { currency: "USD", as_of: "2026-12-24T00:00:00Z" }), /max_quote_age_required/);
  const q = (amount, x = {}) => ({ amount, currency: "USD", quoted_at: "2026-12-01T00:00:00Z", source_id: "synthetic", ...x }), o = { currency: "USD", as_of: "2026-12-24T00:00:00Z", max_quote_age_days: 30 };
  const all = { compute: q("100"), storage: q("20.10"), egress: q("0"), requests: q("5.005"), operations: q("50") };
  assert.deepEqual(monthlyCost(all, o), { currency: "USD", status: "calculated", total: "175.11", known_subtotal: "175.11", missing: [] });
  assert.equal(monthlyCost({ ...all, egress: undefined }, o).total, null); assert.deepEqual(monthlyCost({ ...all, egress: { amount: null } }, o).missing, ["egress:unknown"]);
  assert.deepEqual(monthlyCost({ ...all, compute: q("1", { quoted_at: "2026-11-01T00:00:00Z" }) }, o).missing, ["compute:expired_quote"]);
  assert.deepEqual(monthlyCost({ ...all, compute: q("1", { currency: "EUR" }) }, o).missing, ["compute:currency"]);
});
test("gaps found by the mutation run: position zero, depth one, malformed references, empty stake, and quote limits", () => {
  is(ETH, B(0), { finalized: R(0) }, "finalized"); assert.throws(() => finalityOf(ETH, { position: 1 }, {}, at), /invalid_block_reference/); assert.throws(() => finalityOf(ETH, { position: -1, hash: "h" }, {}, at), /invalid_block_reference/); is(ETH, B(1), { finalized: { position: 1.5, hash: "h1.5" } }, "unknown", "finalized_reference_not_on_held_chain");
  is(BTC, B(5), { policy_depth: 1, tip: R(5) }, "policy_depth"); assert.throws(() => finalityOf(BTC, B(5), { policy_depth: 0, tip: R(5) }, at), /invalid_policy_depth/); is(SOL, B(5, { epoch: 1065 }), { certificates: [{ ...R(6), round_one: 0, total_stake: 0 }] }, "observed", "no_finalization_certificate");
  const base = { amount: "5", currency: "USD", source_id: "synthetic" }, parts = (x) => Object.fromEntries(["compute", "storage", "egress", "requests", "operations"].map((k) => [k, { ...base, quoted_at: "2026-12-24T00:00:00Z", ...x }])), run = (x, max = 1) => monthlyCost(parts(x), { currency: "USD", as_of: "2026-12-24T00:00:00Z", max_quote_age_days: max });
  assert.equal(run({}, 0).missing.length, 0); assert.equal(run({ quoted_at: "2026-12-23T00:00:00Z" }).missing.length, 0); for (const [x, why] of [[{ currency: "EUR" }, "currency"], [{ source_id: "" }, "no_source"], [{ quoted_at: "2026-12-25T00:00:00Z" }, "future_quote"], [{ quoted_at: "2026-12-22T00:00:00Z" }, "expired_quote"]]) { const c = run(x); assert.deepEqual(c.missing, Object.keys(parts({})).map((k) => `${k}:${why}`)); assert.equal(c.total, null); assert.equal(c.known_subtotal, "0.00"); }
});
test("no voting power at all is not two thirds of it", () => { for (const [v, t] of [[0, 0], [1, 0]]) is(POL, B(10), { milestone: { ...R(10), voting_power: v, total_power: t } }, "observed", "milestone_below_two_thirds"); });
