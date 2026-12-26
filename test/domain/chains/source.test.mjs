// A replay as a chain source, checked without the website. The run through the website's interface is in upstream/.
import test from "node:test";
import assert from "node:assert/strict";
import { ReplayError, createReplay, restoreReplay } from "../../../src/domain/chains/replay.mjs";
import { chainSource } from "../../../src/domain/chains/source.mjs";
import { NETS, story } from "./tapes.mjs";

const replayOf = (s, ...tapes) => { const r = createReplay({ network: s.network, start: s.start, maxRewind: 10 }); tapes.flat().forEach((m) => r.apply(m)); return r; };
const code = async (p) => { try { await p; return "ok"; } catch (e) { assert.ok(e instanceof ReplayError, String(e)); return `${e.code}:${e.detail}`; } };

test("a source answers from the canonical branch only, with the block it read", async () => {
  for (const name of Object.keys(NETS)) {
    const s = story(name), r = replayOf(s, s.first, s.fork), src = chainSource(r, s), P = s.at; assert.deepEqual(await src.identifyNetwork(), { value: { networkId: s.network, genesisHash: "genesis" } });
    assert.deepEqual(await src.getHead({ tag: "latest" }), { value: { number: P(6), hash: "b6" }, block: { number: P(6), hash: "b6" }, finality: "latest" }); if (!s.work) assert.deepEqual((await src.getHead({ tag: "finalized" })).value, { number: P(2), hash: "a2" });
    assert.deepEqual((await src.getBlock({ block: P(4) })).value, { number: P(4), hash: "b4", parentHash: "a3", timestamp: Date.UTC(2026, 0, 1) / 1_000 + 48 }); assert.equal(await code(src.getBlock({ blockHash: "a4" })), "unavailable:orphaned"); assert.equal(await code(src.getBlock({ blockHash: "zz" })), "unavailable:block_not_held"); assert.equal(await code(src.getBlock({ block: P(7) })), "unavailable:block_not_held"); assert.equal(await code(src.getBlock({ block: P(5), blockHash: "b4" })), "unavailable:block_and_hash_disagree"); assert.equal(await code(src.getBlock({ blockHash: "g" })), "unavailable:parent_or_time_not_held");
    const logs = await src.getLogs({ fromBlock: P(3), toBlock: P(5) }); assert.deepEqual(logs.value.map((l) => [l.blockNumber, l.blockHash, l.logIndex]), [["a3", 3], ["b4", 4], ["b5", 5]].flatMap(([h, n]) => [0, 1].map((i) => [P(n), h, i]))); assert.deepEqual(logs.block, { number: P(5), hash: "b5" });
  }
});
test("a gap, an unresolved head or a halt is an error and never a shorter answer", async () => {
  const s = story("ethereum"), P = s.at, header = chainSource(replayOf(s, s.first, s.fork, s.missing_header), s), logs = chainSource(replayOf(s, s.first, s.fork, s.missing_logs), s), halted = chainSource(replayOf(s, s.first, s.conflict), s);
  assert.equal(await code(header.getHead({ tag: "latest" })), "unavailable:head_unresolved"); assert.equal(await code(header.getBlock({ blockHash: "b8" })), "unavailable:not_canonical"); assert.equal(await code(logs.getLogs({ fromBlock: P(6), toBlock: P(8) })), "unavailable:logs_incomplete"); assert.equal(await code(logs.getLogs({ fromBlock: P(8), toBlock: P(8) })), "ok"); assert.equal(await code(logs.getLogs({ fromBlock: P(1), toBlock: P(6) })), "ok");
  for (const q of [halted.identifyNetwork(), halted.getHead({ tag: "finalized" }), halted.getBlock({ blockHash: "a1" }), halted.getLogs({ fromBlock: P(1), toBlock: P(1) })]) assert.equal(await code(q), "unavailable:halted:finalized_conflict");
  const src = chainSource(replayOf(s, s.first), { ...s, maxRange: 3 }); assert.equal(await code(src.getLogs({ fromBlock: P(1), toBlock: P(4) })), "range_too_large:3"); assert.equal(await code(src.getLogs({ fromBlock: P(1), toBlock: P(3) })), "ok"); assert.equal(await code(src.getLogs({ fromBlock: P(0), toBlock: P(1) })), "unavailable:before_the_start"); assert.equal(await code(src.getLogs({ fromBlock: P(5), toBlock: P(6) })), "unavailable:block_not_held");
});
test("Bitcoin has no finalized head, and a Solana range has to end at a block", async () => {
  const b = story("bitcoin"), s = story("solana"), src = chainSource(replayOf(s, s.first), s); assert.equal(await code(chainSource(replayOf(b, b.first), b).getHead({ tag: "finalized" })), "unsupported:no_protocol_finality");
  assert.equal(await code(src.getLogs({ fromBlock: s.at(1), toBlock: s.at(3) + 1 })), "unavailable:range_end_is_not_a_block"); assert.equal((await src.getLogs({ fromBlock: s.at(1) + 1, toBlock: s.at(3) })).value.length, 4, "it may begin at a skipped slot, because the next block proves the skip");
});
test("a block without a time is not given one", async () => { const s = story("ethereum"), { effective_at: _t, ...bare } = s.first[0], src = chainSource(replayOf(s, [bare, { network: s.network, op: "head", hash: "a1" }]), s); assert.equal(await code(src.getBlock({ blockHash: "a1" })), "unavailable:parent_or_time_not_held"); assert.equal((await src.getHead({ tag: "latest" })).value.hash, "a1"); });
test("times and source versions stay with the block, also through a checkpoint", () => {
  const s = story("ethereum"), r = replayOf(s, s.first), want = { position: 101, hash: "a1", parent: "g", parent_position: 100, effective_at: s.time(12), header: { observed_at: s.time(15), source_generation: "synthetic/1" }, logs: { items: [0, 1].map((ordinal) => ({ ordinal, account: "a1", delta: "1" })), observed_at: s.time(16), source_generation: "synthetic/1" } };
  assert.deepEqual(r.block("a1"), want); assert.equal(r.block("zz"), null); const saved = r.checkpoint(), again = restoreReplay(structuredClone(saved), { expected: saved.digest, network: s.network }); assert.deepEqual(again.block("a1"), want); assert.equal(again.checkpoint().digest, saved.digest);
  r.block("a1").logs.items.length = 0; assert.deepEqual(r.block("a1"), want, "the answer is a copy");
  const [header] = s.first; r.apply({ ...header, observed_at: s.time(99), source_generation: "synthetic/2" }); assert.deepEqual(r.block("a1"), want, "the first sighting is kept"); assert.throws(() => r.apply({ ...header, effective_at: s.time(13) }), /header_contradiction/); r.apply({ ...header, effective_at: s.time(12).replace("Z", ".000Z") });
  const { effective_at, observed_at: _o, source_generation: _g, ...bare } = header, q = replayOf(s, [bare]); assert.deepEqual([q.block("a1").effective_at, q.block("a1").header, q.block("a1").logs], [null, {}, null]); q.apply(header); assert.equal(q.block("a1").effective_at, effective_at, "a later copy can add the time of the block");
});
test("a field that the replay does not read is refused", () => {
  const s = story("ethereum"), header = s.first[0], logs = s.first[1], why = (m) => { const r = replayOf(s), before = r.checkpoint().digest; try { r.apply(m); return "ok"; } catch (e) { assert.equal(r.checkpoint().digest, before, "nothing was kept"); return e.code; } };
  for (const m of [{ ...header, l1_anchor: "x" }, { ...logs, effective_at: s.time(1) }, { network: s.network, op: "head", hash: "a1", observed_at: s.time(1) }, { network: s.network, op: "finalized", position: 101, hash: "a1", source_generation: "x" }]) assert.equal(why(m), "unknown_field", m.op);
  for (const t of ["2026-01-01", 5, null, "2026-13-01T00:00:00Z"]) { assert.equal(why({ ...header, effective_at: t }), "bad_time", String(t)); assert.equal(why({ ...logs, observed_at: t }), "bad_time", String(t)); } for (const g of ["", 1, null]) assert.equal(why({ ...header, source_generation: g }), "bad_source_generation"); assert.equal(why({ network: s.network, op: "constructor" }), "unknown_message");
});
