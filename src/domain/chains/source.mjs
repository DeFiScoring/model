// A replay as a read-only chain source: network, head, block and logs.
//
// It answers only from canonical blocks with complete records. A gap, an
// orphan, a halt or a missing time is an error with a code from the product's
// closed set, never a shorter list or an older block. Balances are not
// offered: the replay adds up changes and does not know where they started.
import { ReplayError } from "./replay.mjs";
import { network } from "./profiles.mjs";

const fail = (code, why) => { throw new ReplayError(code, why); };

/** `genesis` names the chain apart from its ID. Every operation answers { value, block, finality } or throws ReplayError with `unavailable` or `unsupported`. */
export function chainSource(replay, { network: id, genesis, maxRange = 1_000 }) {
  const slots = network(id).position === "slot", byWork = network(id).regimes[0].kind === "work_depth";
  const live = () => { const st = replay.status(); if (st.state === "halted") fail("unavailable", `halted:${st.reason}`); return st; };
  const at = (hash, finality) => { const { position, hash: h } = replay.block(hash); return { block: { number: position, hash: h }, finality }; };
  function canonical(hash) {
    const b = hash === null ? null : replay.block(hash); if (!b) fail("unavailable", "block_not_held");
    if (replay.canonicalAt(b.position) !== hash) fail("unavailable", replay.snapshot().orphans.includes(hash) ? "orphaned" : "not_canonical");
    return b;
  }
  return {
    async identifyNetwork() { live(); return { value: { networkId: id, genesisHash: genesis } }; },
    async getHead({ tag }) {
      const st = live(); let hash;
      if (tag === "finalized") { if (byWork) fail("unsupported", "no_protocol_finality"); hash = replay.snapshot().finalized.hash; }
      else { if (st.missing_header) fail("unavailable", "head_unresolved"); hash = replay.snapshot().tip; }
      const x = at(hash, tag); return { value: { ...x.block }, ...x };
    },
    async getBlock({ block, blockHash }) {
      live(); const b = canonical(blockHash ?? replay.canonicalAt(block));
      if (blockHash !== undefined && block !== undefined && b.position !== block) fail("unavailable", "block_and_hash_disagree");
      if (b.parent === null || b.effective_at === null) fail("unavailable", "parent_or_time_not_held");
      return { value: { number: b.position, hash: b.hash, parentHash: b.parent, timestamp: Math.floor(Date.parse(b.effective_at) / 1_000) }, ...at(b.hash, "at_block") };
    },
    /** Every canonical block of the range must be held with its complete logs. For a slot network a skipped slot must be proven by the block after it. */
    async getLogs({ fromBlock, toBlock }) {
      live(); if (toBlock - fromBlock >= maxRange) fail("range_too_large", String(maxRange));
      const blocks = []; let hash = replay.canonicalAt(toBlock);
      if (hash === null) fail("unavailable", slots ? "range_end_is_not_a_block" : "block_not_held");
      const end = hash;
      for (;;) {
        const b = canonical(hash), s = replay.supports(hash); if (b.position < fromBlock) break;
        if (!s.supported) fail("unavailable", s.reason); if (b.parent === null) fail("unavailable", "before_the_start");
        blocks.push(b);
        if (b.parent_position < fromBlock) break; hash = b.parent;
      }
      return { value: blocks.reverse().flatMap((b) => b.logs.items.map((x) => ({ blockNumber: b.position, blockHash: b.hash, logIndex: x.ordinal, account: x.account, delta: x.delta }))), ...at(end, "at_block") };
    },
  };
}
