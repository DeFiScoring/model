// Finality evaluation. Each rule consumes evidence and returns one status:
//
//   finalized     irreversible under the network's own rule
//   safe          derived from data on a parent chain that is not yet final
//   policy_depth  buried to a caller-supplied depth (never called finalized)
//   observed      seen on the current best chain, reversible
//   orphaned      not on the canonical chain
//   unknown       the evidence is missing or contradictory
//
// Missing evidence never upgrades a status. `canonicalAt(position)` returns
// the canonical hash we hold for that position, or null.
import { regimeAt, network } from "./profiles.mjs";

const out = (status, reason, extra = {}) => Object.freeze({ status, reason, ...extra });
const pos = (n) => Number.isSafeInteger(n) && n >= 0;
/** A reference {position, hash} counts only if it is on the chain we hold. */
const onChain = (ref, canonicalAt) => !!ref && pos(ref.position) && canonicalAt(ref.position) === ref.hash;
const twoThirds = (power, total) => BigInt(power) * 3n >= BigInt(total) * 2n && BigInt(total) > 0n;

const RULES = {
  checkpoint_tag(b, ev, at) {
    if (ev.finalized && !onChain(ev.finalized, at)) return out("unknown", "finalized_reference_not_on_held_chain");
    if (ev.finalized && b.position <= ev.finalized.position) return out("finalized", "at_or_below_finalized_checkpoint");
    if (ev.safe && onChain(ev.safe, at) && b.position <= ev.safe.position) return out("safe", "at_or_below_safe_head");
    return out("observed", ev.finalized ? "above_finalized_checkpoint" : "finalized_head_unavailable");
  },
  milestone(b, ev, at) {
    const m = ev.milestone;
    if (!m) return out("observed", "no_milestone");
    if (!twoThirds(m.voting_power, m.total_power)) return out("observed", "milestone_below_two_thirds");
    if (!onChain(m, at)) return out("unknown", "milestone_hash_not_on_held_chain");
    return b.position <= m.position ? out("finalized", "at_or_below_milestone") : out("observed", "above_milestone");
  },
  justified_pair(b, ev, at) {
    // Finalized: justified, and its direct child is justified. Ancestors follow.
    const justified = new Set((ev.attestations ?? []).filter((a) => twoThirds(a.votes, a.validators) && onChain(a, at)).map((a) => a.position));
    for (const p of justified) if (p >= b.position && justified.has(p + 1)) return out("finalized", "justified_with_justified_child", { via: p });
    if (justified.has(b.position)) return out("observed", "justified_only");
    if (ev.policy_depth !== undefined) return depth(b, ev, at, "fast_finality_absent");
    return out("observed", "not_justified");
  },
  work_depth(b, ev, at) { return depth(b, ev, at, "proof_of_work"); },
  rooted_slot(b, ev, at) {
    if (!ev.rooted) return out("observed", "no_rooted_slot");
    if (!onChain(ev.rooted, at)) return out("unknown", "root_not_on_held_chain");
    return b.position <= ev.rooted.position ? out("finalized", "at_or_below_rooted_slot") : out("observed", "above_rooted_slot");
  },
  certificate(b, ev, at) {
    // 80% of stake in one round, or 60% in each of two rounds. Ancestors of a
    // finalized block are finalized with it.
    for (const c of ev.certificates ?? []) {
      if (c.position < b.position || !onChain(c, at)) continue;
      const pct = (x) => BigInt(x) * 100n, total = BigInt(c.total_stake);
      if (total <= 0n) continue;
      if (c.round_one !== undefined && pct(c.round_one) >= 80n * total) return out("finalized", "fast_certificate", { via: c.position });
      if (c.round_one !== undefined && c.round_two !== undefined && pct(c.round_one) >= 60n * total && pct(c.round_two) >= 60n * total) return out("finalized", "two_round_certificate", { via: c.position });
    }
    return out("observed", "no_finalization_certificate");
  },
  acceptance(b, ev, at, regime) {
    if (!ev.last_accepted) return out("unknown", "last_accepted_unavailable");
    if (!onChain(ev.last_accepted, at)) return out("unknown", "last_accepted_not_on_held_chain");
    if (b.position > ev.last_accepted.position) return out("observed", "not_accepted");
    if (regime.id === "snowman-synchronous") return out("finalized", "accepted", { receipts: "available", state_root: "committed" });
    const reached = (ref) => (ref ? (onChain(ref, at) && b.position <= ref.position ? "available" : "pending") : "unknown");
    return out("finalized", "accepted", { receipts: reached(ev.last_executed), state_root: reached(ev.last_settled) === "available" ? "committed" : reached(ev.last_settled) });
  },
  l1_derived(b, ev, at) {
    const batch = (ev.batches ?? []).find((x) => b.position >= x.first && b.position <= x.last);
    if (!batch) return out("observed", "not_in_a_posted_batch");
    if (typeof batch.last_hash !== "string") return out("unknown", "batch_hash_missing");
    if (at(batch.last) !== batch.last_hash) return out("unknown", "batch_does_not_match_held_l2_chain");
    const l1 = ev.l1;
    if (!l1 || typeof l1.canonicalAt !== "function") return out("unknown", "l1_view_unavailable");
    if (l1.canonicalAt(batch.l1.position) !== batch.l1.hash) return out("unknown", "batch_block_not_on_l1_canonical_chain");
    const within = (ref) => onChain(ref, l1.canonicalAt) && batch.l1.position <= ref.position;
    if (within(l1.finalized)) return out("finalized", "batch_in_finalized_l1_block", { l1: batch.l1 });
    if (within(l1.safe)) return out("safe", "batch_in_safe_l1_block", { l1: batch.l1 });
    return out("observed", "batch_posted_l1_not_safe", { l1: batch.l1 });
  },
};

function depth(b, ev, at, basis) {
  if (ev.policy_depth === undefined) return out("observed", "no_depth_policy", { basis });
  if (!Number.isSafeInteger(ev.policy_depth) || ev.policy_depth < 1) throw new TypeError("invalid_policy_depth");
  if (!onChain(ev.tip, at)) return out("unknown", "tip_not_on_held_chain", { basis });
  const confirmations = ev.tip.position - b.position + 1;
  return confirmations >= ev.policy_depth ? out("policy_depth", "probabilistic", { basis, confirmations }) : out("observed", "below_policy_depth", { basis, confirmations });
}

/** block: {position, hash, epoch?, time?}. */
export function finalityOf(networkId, block, evidence, canonicalAt) {
  const n = network(networkId);
  if (n.replay === "unsupported") return out("unknown", "unsupported_network");
  if (!pos(block?.position) || typeof block.hash !== "string") throw new TypeError("invalid_block_reference");
  const held = canonicalAt(block.position);
  if (held === null || held === undefined) return out("unknown", "position_not_held");
  if (held !== block.hash) return out("orphaned", "not_on_canonical_chain");
  const regime = regimeAt(networkId, block);
  const r = RULES[regime.kind](block, evidence ?? {}, canonicalAt, regime);
  return Object.freeze({ ...r, regime: regime.id });
}
