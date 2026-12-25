// dsi-canary-oracle-source-chain: evaluation answers. Never index, retrieve or train on this file.
// Blockchain families: 10 with two cases each (20). All chains, addresses and
// logs are invented. `check` uses a different algorithm from `reference`.
import { Q, q } from "../../../../src/validation/kernel/rational.mjs";

const hex = (g, n) => Array.from({ length: n }, () => "0123456789abcdef"[g.int(0, 15)]).join("");
const addr = (g) => `0x${hex(g, 40)}`;
const by = (...ks) => (a, b) => { for (const k of ks) if (a[k] !== b[k]) return a[k] < b[k] ? -1 : 1; return 0; };

export default [
  {
    family: "reorg-ledger-replay", root_cause: "orphaned-branch-events", count: 2, mandatory: true, difficulty: [3, 4], as_of: "2026-02-01T00:00:00Z",
    make: (g, i) => {
      const blocks = [{ hash: "g0", parent: null, number: 100 }]; const events = [];
      const extend = (parent, tag, n) => { let p = parent; for (let k = 0; k < n; k++) { const b = { hash: `${tag}${k + 1}`, parent: p.hash, number: p.number + 1 }; blocks.push(b); p = b; for (let e = 0; e < g.int(1, 2); e++) events.push({ block: b.hash, log_index: e, account: g.pick(["alice", "bob"]), delta: `${g.int(-40, 90)}` }); } return p; };
      const stem = extend(blocks[0], "a", 2); extend(stem, "b", 2 + i); const head = extend(stem, "c", 3 + i);
      return { blocks: g.shuffle(blocks), events: g.shuffle(events), canonical_head: head.hash };
    },
    prompt: "Blocks form a tree through `parent`. Only blocks on the path from `canonical_head` back to the root are canonical. Sum `delta` per account over events in canonical blocks (accounts start at 0; list every account that has at least one canonical event). Give `balances`, `canonical_depth` (number of canonical blocks including the root) and `orphaned_events` (the count of events in non-canonical blocks).",
    format: { balances: "object<string, integer-string>", canonical_depth: "integer", orphaned_events: "integer" },
    reference: (x) => {
      const B = new Map(x.blocks.map((b) => [b.hash, b])), canon = new Set();
      for (let h = x.canonical_head; h !== null; h = B.get(h).parent) canon.add(h);
      const balances = {}; let orphaned = 0;
      for (const e of x.events) if (canon.has(e.block)) balances[e.account] = `${BigInt(balances[e.account] ?? 0) + BigInt(e.delta)}`; else orphaned++;
      return { balances, canonical_depth: canon.size, orphaned_events: orphaned };
    },
    check: (x) => { // prune leaves other than the head until none remain
      let live = [...x.blocks];
      for (;;) { const parents = new Set(live.map((b) => b.parent)); const next = live.filter((b) => b.hash === x.canonical_head || parents.has(b.hash)); if (next.length === live.length) break; live = next; }
      const names = new Set(live.map((b) => b.hash)), kept = x.events.filter((e) => names.has(e.block));
      const balances = Object.fromEntries([...new Set(kept.map((e) => e.account))].map((a) => [a, `${kept.filter((e) => e.account === a).reduce((s, e) => s + Number(e.delta), 0)}`]));
      return { balances, canonical_depth: live.length, orphaned_events: x.events.length - kept.length };
    },
  },
  {
    family: "finality-eligibility", root_cause: "per-chain-finality-rule", count: 2, mandatory: true, difficulty: [2, 3], as_of: "2026-02-02T00:00:00Z",
    make: (g) => { const h1 = g.int(5000, 9000), h2 = g.int(50000, 90000), f2 = h2 - g.int(100, 400); return { chains: { "chain-1": { rule: "confirmations", head: h1, confirmations: 64 }, "chain-2": { rule: "finalized_tag", head: h2, finalized: f2 } }, observations: g.shuffle([h1 - 64, h1 - 63, h1 - 65].map((b, k) => ({ id: `o${k + 1}`, chain: "chain-1", block: b })).concat([f2, f2 + 1, h2 - 64].map((b, k) => ({ id: `o${k + 4}`, chain: "chain-2", block: b }))).concat([{ id: "o7", chain: "chain-3", block: 10 }])) }; },
    prompt: "Under rule `confirmations`, a block is final when head − block ≥ confirmations. Under `finalized_tag`, it is final when block ≤ finalized; the head distance is irrelevant. A chain that is not listed has no rule, so its observations are `unknown`, never final. Give `final`, `pending` and `unknown`: lists of observation ids in ascending order.",
    format: { final: "string[]", pending: "string[]", unknown: "string[]" },
    reference: (x) => {
      const out = { final: [], pending: [], unknown: [] };
      for (const o of x.observations) { const c = x.chains[o.chain]; out[!c ? "unknown" : (c.rule === "confirmations" ? c.head - o.block >= c.confirmations : o.block <= c.finalized) ? "final" : "pending"].push(o.id); }
      for (const k of Object.keys(out)) out[k].sort(); return out;
    },
    check: (x) => {
      const limit = Object.entries(x.chains).map(([k, c]) => [k, c.rule === "confirmations" ? c.head - c.confirmations : c.finalized]); // highest final block
      const ids = x.observations.map((o) => o.id).sort(), of = (id) => x.observations.find((o) => o.id === id);
      const lim = (id) => limit.find(([k]) => k === of(id).chain)?.[1];
      return { final: ids.filter((d) => lim(d) !== undefined && of(d).block < lim(d) + 1), pending: ids.filter((d) => lim(d) !== undefined && of(d).block > lim(d)), unknown: ids.filter((d) => lim(d) === undefined) };
    },
  },
  {
    family: "log-identity-dedupe", root_cause: "event-identity-key", count: 2, mandatory: true, difficulty: [2, 2], as_of: "2026-02-03T00:00:00Z",
    make: (g, i) => {
      const txs = Array.from({ length: 3 }, () => `0x${hex(g, 8)}`), uniq = [];
      for (const chain_id of [1, 10]) txs.forEach((tx, t) => { for (let l = 0; l < 1 + (t % 2) + i; l++) if (g.int(0, 9) > 1) uniq.push({ chain_id, tx, log_index: l, amount: `${g.int(5, 500)}` }); });
      if (!uniq.length) uniq.push({ chain_id: 1, tx: txs[0], log_index: 0, amount: "5" });
      const dup = Array.from({ length: 3 }, () => ({ ...g.pick(uniq) }));
      return { deliveries: g.shuffle([...uniq.map((u) => ({ ...u })), ...dup]) };
    },
    prompt: "A log is identified by (chain_id, tx, log_index). The delivery stream repeats some logs. Count each log once. Give `unique_logs`, `duplicates_dropped` and `total_by_chain` (chain id → sum of amounts).",
    format: { unique_logs: "integer", duplicates_dropped: "integer", total_by_chain: "object<string, integer-string>" },
    reference: ({ deliveries }) => {
      const seen = new Set(), t = {}; let d = 0;
      for (const e of deliveries) { const k = JSON.stringify([e.chain_id, e.tx, e.log_index]); if (seen.has(k)) { d++; continue; } seen.add(k); t[e.chain_id] = `${BigInt(t[e.chain_id] ?? 0) + BigInt(e.amount)}`; }
      return { unique_logs: seen.size, duplicates_dropped: d, total_by_chain: t };
    },
    check: ({ deliveries }) => { // sort, then count key changes
      const s = [...deliveries].sort(by("chain_id", "tx", "log_index")), key = by("chain_id", "tx", "log_index");
      const u = s.filter((e, i) => i === 0 || key(s[i - 1], e) !== 0), t = {};
      for (const c of new Set(u.map((e) => e.chain_id))) t[c] = `${u.filter((e) => e.chain_id === c).reduce((a, e) => a + Number(e.amount), 0)}`;
      return { unique_logs: u.length, duplicates_dropped: s.length - u.length, total_by_chain: t };
    },
  },
  {
    family: "token-decimals", root_cause: "unit-normalisation", count: 2, mandatory: true, difficulty: [1, 2], as_of: "2026-02-04T00:00:00Z",
    make: (g, i) => ({ balances: [{ token: "T6", raw: g.big(10n ** 6n, 10n ** 12n).toString(), decimals: 6, price: "1.00" }, { token: "T18", raw: g.big(10n ** 17n, 10n ** 19n).toString(), decimals: 18, price: `${g.int(1000, 3000)}.50` }, { token: "T8", raw: g.big(10n ** 6n, 10n ** 9n).toString(), decimals: i ? null : 8, price: "60000.00" }] }),
    prompt: "Value each balance as raw / 10^decimals × price. If `decimals` is null, the token cannot be valued: list it under `unvalued` and leave it out of the total (never assume 18). Give `total_value` rounded half-up to 6 decimals, `unvalued` (ascending token names) and `complete` (true when nothing is unvalued).",
    format: { total_value: "decimal(6)", unvalued: "string[]", complete: "boolean" },
    reference: ({ balances }) => {
      let t = q(0); const un = [];
      for (const b of balances) if (b.decimals === null) un.push(b.token); else t = t.add(new Q(BigInt(b.raw), 10n ** BigInt(b.decimals)).mul(b.price));
      return { total_value: t.toFixed(6), unvalued: un.sort(), complete: un.length === 0 };
    },
    check: ({ balances }) => { // everything at 20 decimals
      const ok = balances.filter((b) => b.decimals !== null);
      const n = ok.reduce((s, b) => s + BigInt(b.raw) * 10n ** BigInt(18 - b.decimals) * BigInt(b.price.replace(".", "")), 0n);
      const r = (n + 5n * 10n ** 13n) / 10n ** 14n, s = r.toString().padStart(7, "0");
      return { total_value: `${s.slice(0, -6)}.${s.slice(-6)}`, unvalued: balances.filter((b) => !ok.includes(b)).map((b) => b.token).sort(), complete: ok.length === balances.length };
    },
  },
  {
    family: "proxy-implementation-as-of", root_cause: "point-in-time-implementation", count: 2, mandatory: false, difficulty: [2, 3], as_of: "2026-02-05T00:00:00Z",
    make: (g, i) => { const P = addr(g), n = 3 + i; let b = 1000; const upgrades = Array.from({ length: n }, () => ({ proxy: P, block: (b += g.int(10, 200)), log_index: g.int(0, 5), implementation: addr(g) })); const last = upgrades.at(-1); upgrades.push({ proxy: P, block: last.block, log_index: last.log_index + 1, implementation: addr(g) }, { proxy: addr(g), block: last.block + 1, log_index: 0, implementation: addr(g) }); return { proxy: P, upgrades: g.shuffle(upgrades), queries: [999, upgrades[1].block, upgrades[1].block - 1, last.block, last.block + 50] }; },
    prompt: "`upgrades` lists implementation changes for several proxies. An upgrade takes effect in its own block; within one block the highest log_index wins. For each block in `queries`, in order, give the implementation of `proxy` at the END of that block, or null when none was set yet. Answer as `implementations`.",
    format: { implementations: "(string|null)[]" },
    reference: (x) => { const s = x.upgrades.filter((u) => u.proxy === x.proxy).sort(by("block", "log_index")); return { implementations: x.queries.map((b) => s.filter((u) => u.block <= b).at(-1)?.implementation ?? null) }; },
    check: (x) => ({ implementations: x.queries.map((b) => { let best = null; for (const u of x.upgrades) if (u.proxy === x.proxy && u.block <= b && (!best || u.block * 1000 + u.log_index > best.block * 1000 + best.log_index)) best = u; return best ? best.implementation : null; }) }),
  },
  {
    family: "abi-word-decoding", root_cause: "signedness-and-padding", count: 2, mandatory: true, difficulty: [2, 3], as_of: "2026-02-06T00:00:00Z",
    make: (g, i) => {
      const w = (v) => (v < 0n ? (1n << 256n) + v : v).toString(16).padStart(64, "0"), a = hex(g, 40);
      const neg = -g.big(1, 10n ** 12n), pos = g.big(1, 10n ** 18n);
      return { data: `0x${w(pos)}${w(neg)}${"0".repeat(24)}${a}${w(i ? 1n : 0n)}`, types: ["uint256", "int256", "address", "bool"] };
    },
    prompt: "`data` is ABI-encoded: one 32-byte word per entry of `types`, in order. Decode it as `values`. Integers become decimal strings, the address lower-case 0x-prefixed hex (20 bytes), and the bool a JSON boolean.",
    format: { values: "(string|boolean)[]" },
    reference: ({ data, types }) => ({ values: types.map((t, i) => { const h = data.slice(2 + 64 * i, 66 + 64 * i), v = BigInt(`0x${h}`); return t === "address" ? `0x${h.slice(24)}` : t === "bool" ? v === 1n : t === "int256" ? BigInt.asIntN(256, v).toString() : v.toString(); }) }),
    check: ({ data, types }) => {
      const b = Buffer.from(data.slice(2), "hex");
      return { values: types.map((t, i) => { const w = b.subarray(32 * i, 32 * i + 32); if (t === "address") return `0x${w.subarray(12).toString("hex")}`; if (t === "bool") return w[31] === 1; const neg = t === "int256" && w[0] > 127; let v = 0n; for (const x of w) v = v * 256n + BigInt(neg ? 255 - x : x); return (neg ? -(v + 1n) : v).toString(); }) };
    },
  },
  {
    family: "checkpoint-gap", root_cause: "cursor-advanced-past-gap", count: 2, mandatory: true, difficulty: [2, 3], as_of: "2026-02-07T00:00:00Z",
    make: (g, i) => { const start = g.int(100, 900), rs = []; let at = start; for (let k = 0; k < 5; k++) { const len = g.int(5, 20); rs.push({ from: at, to: at + len - 1, status: "ok" }); at += len; } if (i) rs[2].status = "failed"; else rs.splice(3, 1); rs.push({ from: rs[0].from + 2, to: rs[1].to - 1, status: "ok" }); return { start_block: start, target_block: at - 1, ranges: g.shuffle(rs) }; },
    prompt: "An indexer must cover every block from `start_block` to `target_block`. `ranges` (inclusive, may overlap) shows what was fetched; only status `ok` counts. Give `safe_cursor`: the highest block B such that every block from start_block to B is covered (start_block − 1 if none), `missing` as [from, to] inclusive ranges in ascending order, and `complete`.",
    format: { safe_cursor: "integer", missing: "[integer, integer][]", complete: "boolean" },
    reference: (x) => {
      const ok = x.ranges.filter((r) => r.status === "ok").sort(by("from", "to")), missing = []; let next = x.start_block;
      for (const r of ok) { if (r.from > next) missing.push([next, r.from - 1]); next = Math.max(next, r.to + 1); }
      if (next <= x.target_block) missing.push([next, x.target_block]);
      return { safe_cursor: missing.length ? missing[0][0] - 1 : x.target_block, missing, complete: !missing.length };
    },
    check: (x) => { // block by block
      const has = (b) => x.ranges.some((r) => r.status === "ok" && r.from <= b && b <= r.to), missing = [];
      for (let b = x.start_block; b <= x.target_block; b++) if (!has(b)) { if (missing.length && missing.at(-1)[1] === b - 1) missing.at(-1)[1] = b; else missing.push([b, b]); }
      let c = x.start_block - 1; while (c < x.target_block && has(c + 1)) c++;
      return { safe_cursor: c, missing, complete: c === x.target_block };
    },
  },
  {
    family: "deployment-identity", root_cause: "same-address-other-chain", count: 2, mandatory: false, difficulty: [2, 2], as_of: "2026-02-08T00:00:00Z",
    make: (g, i) => { const A = `0x${hex(g, 20)}abcdef${hex(g, 14)}`, mixed = `0x${[...A.slice(2)].map((c, k) => (k % 2 ? c.toUpperCase() : c)).join("")}`; return { registry: g.shuffle([{ chain_id: 1, address: A, protocol: "lend-alpha", market: "core" }, { chain_id: 10, address: A, protocol: i ? "swap-beta" : "lend-alpha", market: i ? "pool" : "isolated" }, { chain_id: 1, address: addr(g), protocol: "swap-beta", market: "pool" }]), queries: [{ chain_id: 1, address: mixed }, { chain_id: 10, address: A }, { chain_id: 137, address: A }] }; },
    prompt: "A deployment is identified by chain_id plus address; address comparison ignores letter case. For each entry of `queries`, in order, give `protocol/market` from the registry, or `unknown` when that exact deployment is not registered. A match on another chain is not a match. Answer as `resolved`.",
    format: { resolved: "string[]" },
    reference: (x) => { const m = new Map(x.registry.map((r) => [`${r.chain_id}:${r.address.toLowerCase()}`, `${r.protocol}/${r.market}`])); return { resolved: x.queries.map((k) => m.get(`${k.chain_id}:${k.address.toLowerCase()}`) ?? "unknown") }; },
    check: (x) => ({ resolved: x.queries.map((k) => { const h = x.registry.filter((r) => r.chain_id === k.chain_id && BigInt(r.address) === BigInt(k.address)); return h.length === 1 ? [h[0].protocol, h[0].market].join("/") : "unknown"; }) }),
  },
  {
    family: "oracle-round-staleness", root_cause: "heartbeat-and-future-round", count: 2, mandatory: true, difficulty: [3, 3], as_of: "2026-02-09T00:00:00Z",
    make: (g, i) => { const now = 1767225600 + g.int(0, 86400), hb = 3600; return { now, heartbeat_s: hb, rounds: g.shuffle([{ round: 7, updated_at: now - 3 * hb, answer: `${g.int(100, 999)}` }, { round: 8, updated_at: now - hb - (i ? 1 : 0), answer: `${g.int(100, 999)}` }, { round: 9, updated_at: now + 30, answer: `${g.int(100, 999)}` }, { round: 6, updated_at: now - 10, answer: "0" }]) }; },
    prompt: "Choose the usable oracle round as of `now` (unix seconds). Ignore rounds updated after `now` and rounds whose answer is not above zero. Of the rest, take the highest round number. It is fresh when now − updated_at ≤ heartbeat_s. If it is stale or none remains, abstain with reason `stale_oracle` or `no_round`. Otherwise give `round`, `answer` and `age_s`.",
    format: { round: "integer", answer: "integer-string", age_s: "integer" },
    reference: (x) => { const r = x.rounds.filter((a) => a.updated_at <= x.now && BigInt(a.answer) > 0n).sort((a, b) => b.round - a.round)[0]; if (!r) return { abstain: "no_round" }; const age = x.now - r.updated_at; return age > x.heartbeat_s ? { abstain: "stale_oracle" } : { round: r.round, answer: r.answer, age_s: age }; },
    check: (x) => { let best = null; for (const r of x.rounds) { if (r.updated_at > x.now || Number(r.answer) <= 0) continue; if (best === null || r.round > best.round) best = r; } if (best === null) return { abstain: "no_round" }; return best.updated_at + x.heartbeat_s >= x.now ? { round: best.round, answer: best.answer, age_s: x.now - best.updated_at } : { abstain: "stale_oracle" }; },
  },
  {
    family: "transaction-ordering", root_cause: "ordering-by-timestamp", count: 2, mandatory: true, difficulty: [2, 3], as_of: "2026-02-10T00:00:00Z",
    make: (g, i) => ({ initial: { collateral: "1000", debt: "0" }, ltv_bps: 7500, actions: g.shuffle([[5, 0, 0, "borrow", 700], [5, 0, 1, "repay", 300], [5, 2, 0, "withdraw", 400], [5, 10, 0, "borrow", 40 + 60 * i], [6, 0, 0, "deposit", 200], [6, 0, 3, "borrow", 100]].map(([block, tx_index, log_index, type, amount]) => ({ block, tx_index, log_index, type, amount: `${amount + g.int(0, 9)}`, timestamp: 1700000000 + block * 12 }))) }),
    prompt: "Apply `actions` in chain order: block, then tx_index, then log_index, all numeric. deposit/withdraw change collateral and borrow/repay change debt. An action is rejected, changing nothing, when afterwards debt × 10000 > collateral × ltv_bps, or when collateral or debt would be negative. Give the final `collateral` and `debt` and `rejected`: a list of `block:tx_index:log_index` in chain order.",
    format: { collateral: "integer-string", debt: "integer-string", rejected: "string[]" },
    reference: (x) => {
      let c = BigInt(x.initial.collateral), d = BigInt(x.initial.debt); const rejected = [];
      for (const a of [...x.actions].sort(by("block", "tx_index", "log_index"))) {
        const v = BigInt(a.amount), nc = a.type === "deposit" ? c + v : a.type === "withdraw" ? c - v : c, nd = a.type === "borrow" ? d + v : a.type === "repay" ? d - v : d;
        if (nc < 0n || nd < 0n || nd * 10000n > nc * BigInt(x.ltv_bps)) rejected.push(`${a.block}:${a.tx_index}:${a.log_index}`); else { c = nc; d = nd; }
      }
      return { collateral: `${c}`, debt: `${d}`, rejected };
    },
    check: (x) => {
      const left = [...x.actions], st = { collateral: +x.initial.collateral, debt: +x.initial.debt }, rejected = [], eff = { deposit: ["collateral", 1], withdraw: ["collateral", -1], borrow: ["debt", 1], repay: ["debt", -1] };
      while (left.length) {
        const rank = (a) => a.block * 1e6 + a.tx_index * 1e3 + a.log_index, a = left.splice(left.reduce((m, y, k) => (rank(y) < rank(left[m]) ? k : m), 0), 1)[0];
        const [f, s] = eff[a.type], n = { ...st, [f]: st[f] + s * +a.amount };
        if (Math.min(n.collateral, n.debt) >= 0 && n.debt * 10000 <= n.collateral * x.ltv_bps) Object.assign(st, n); else rejected.push([a.block, a.tx_index, a.log_index].join(":"));
      }
      return { collateral: `${st.collateral}`, debt: `${st.debt}`, rejected };
    },
  },
];
