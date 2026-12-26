// Synthetic tapes for the conformance run and for the test of `chainSource`.
// Each network gets the same story: a first branch, then a longer one that
// replaces its last two blocks, then a block with a hole behind it.
export const NETS = Object.freeze({ ethereum: "eip155:1", bitcoin: "bip122:000000000019d6689c085ae165831e93", solana: "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", base: "eip155:8453" });
const time = (n) => new Date(Date.UTC(2026, 0, 1, 0, 0, n)).toISOString().replace(".000", "");

export function story(name) {
  const network = NETS[name], slots = name === "solana", work = name === "bitcoin", at = (n) => 100 + (slots ? 2 * n : n); // every second slot is skipped
  const block = (hash, n, parent, { logs = true } = {}) => [
    { network, op: "header", hash, position: at(n), parent, ...(slots ? { parent_position: at(n - 1) } : {}), ...(work ? { work: "10" } : {}), effective_at: time(12 * n), observed_at: time(12 * n + 3), source_generation: "synthetic/1" },
    ...(logs ? [{ network, op: "logs", block_hash: hash, total: 2, items: [0, 1].map((ordinal) => ({ ordinal, account: hash, delta: "1" })), observed_at: time(12 * n + 4), source_generation: "synthetic/1" }] : []),
  ];
  const line = (tag, from, to, parent) => { const out = []; for (let n = from; n <= to; n++) { out.push(...block(`${tag}${n}`, n, parent)); parent = `${tag}${n}`; } return out; }, head = (hash, seq) => (work ? [] : [{ network, op: "head", hash, seq }]);
  return {
    network, at, time, slots, work, start: { position: at(0), hash: "g" }, genesis: "genesis",
    first: [...line("a", 1, 5, "g"), ...(work ? [] : [{ network, op: "finalized", position: at(2), hash: "a2" }]), ...head("a5", 1)],
    fork: [...line("b", 4, 6, "a3"), ...head("b6", 2)],
    missing_header: [...block("b8", 8, "b7"), ...head("b8", 3)], filled_header: block("b7", 7, "b6"),
    missing_logs: [...block("b7", 7, "b6", { logs: false }), ...block("b8", 8, "b7"), ...head("b8", 3)], filled_logs: block("b7", 7, "b6").slice(1),
    conflict: work ? null : [...line("c", 2, 9, "a1"), ...head("c9", 9)],
  };
}
