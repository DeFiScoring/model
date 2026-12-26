// Opt-in comparison with the authoritative wallet model. The code, with all its
// imports, comes from the Git objects of one pinned commit in a local website
// clone, whatever that clone has checked out. It goes to a temporary directory
// and nothing is copied here. The model file must also have the pinned digest.
// All inputs are synthetic; the two network reads are answered locally.
//   node src/validation/upstream.mjs WEBSITE_CLONE
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { digest, sha256Hex } from "./kernel/canonical.mjs";
import { rng } from "./kernel/prng.mjs";
import { q } from "./kernel/rational.mjs";
import { referenceScore } from "./wallet-credit-reference.mjs";

export const PIN = Object.freeze({ commit: "a76ae67c40f6171a22bb0bbcb54da8df5bf349c5", model: "2026.11", files: { "worker/lib/score.js": "a8a0a309a2f0a4895872e42f832bd2deac75f98577f1e103f92fb26d1e6dc92e" } });
const NOW = Date.parse("2026-12-24T00:00:00Z"), DAY = 86_400_000;

/** Synthetic facts: thresholds, their neighbours, and random values, in cents where money is involved. */
export function sampleFacts(seed, n) {
  const r = rng(seed), money = (c) => q(c).div(100).toString(), out = [];
  const near = (xs, d) => { const x = r.pick(xs); return Math.max(0, x + r.pick([-d, 0, d])); };
  for (let i = 0; i < n; i++) {
    const total = r.int(0, 1) ? near([5000, 25000, 100000, 1000000], 1) : r.int(100, 50_000_000);
    const share = r.int(0, 1) ? near([4000, 6000, 8000, 8005, 9500], 1) : r.int(1000, 10000);
    const top = Math.min(total, Math.max(1, Math.round((total * share) / 10000)));
    const hf = r.int(0, 1) ? near([1000, 1250, 1500, 2000, 3000], 1) : r.int(100, 6000);
    out.push({
      lending: r.int(0, 3) === 0 ? null : r.pick([{ lowest_health_factor: q(hf).div(1000).toString(), has_debt: true }, { lowest_health_factor: q(hf).div(1000).toString(), has_debt: true }, { lowest_health_factor: null, has_debt: true }, { lowest_health_factor: null, has_debt: false }]),
      portfolio: r.pick([null, "unpriced", 1, 1, 1, 1, 1, 1]),
      liquidity: r.int(0, 2) === 0 ? null : { positions: near([2, 5, 20], 1), chains: r.int(1, 3), value_usd: r.int(0, 1) ? money(near([10000, 100000, 1000000, 5000000, 25000000], 1)) : null },
      votes: r.int(0, 3) === 0 ? null : near([0, 1, 5, 25, 100], 1),
      age: r.int(0, 3) === 0 ? null : r.pick([{ days: near([30, 180, 365, 1095], 1), remembered: true }, { days: near([0, 30, 180, 365, 1095], 1), remembered: false }, { days: null, remembered: false }]),
    });
    // Priced, priced without a position list, or nothing priced with 0 to 3 tokens found.
    const f = out.at(-1), active_chains = r.int(0, 5);
    if (f.portfolio === 1) f.portfolio = { total_usd: money(total), top_position_usd: r.int(0, 19) ? money(top) : null, active_chains, tokens: r.int(1, 9) };
    if (f.portfolio === "unpriced") f.portfolio = { total_usd: "0", top_position_usd: null, active_chains, tokens: r.int(0, 3) };
    // One wallet in ten has almost no other facts, so that the scoring gate itself is exercised.
    if (r.int(0, 9) === 0) Object.assign(f, { lending: null, liquidity: null, votes: r.pick([null, 0, 1]) });
  }
  return out;
}

const num = (s) => Number(q(s).toFixed(12));
/** Translates facts to the shapes the authoritative entry point reads. */
export function toUpstream(f) {
  const protocols = [];
  if (f.lending) protocols.push({ protocol: "aave-v3", hasPosition: true, collateralUsd: 1000, debtUsd: f.lending.has_debt ? 400 : 0, healthFactor: f.lending.lowest_health_factor === null ? null : num(f.lending.lowest_health_factor) });
  const chains = [{ chain: "c0", protocols }];
  if (f.liquidity) {
    const k = Math.min(f.liquidity.chains, f.liquidity.positions);
    for (let i = 0; i < k; i++) {
      const n = i ? 1 : f.liquidity.positions - k + 1, p = { protocol: "uniswap-v3-lp", lpCount: n, activeLpCount: n };
      if (f.liquidity.value_usd !== null) Object.assign(p, { lpValueUsd: i ? 0 : num(f.liquidity.value_usd), lpValuedCount: n, lpUnvaluedCount: 0 });
      chains.push({ chain: `lp${i}`, protocols: [p] });
    }
  }
  let portfolio = { success: false };
  if (f.portfolio) {
    const total = num(f.portfolio.total_usd);
    portfolio = { success: true, portfolioFiat: total, activeChains: f.portfolio.active_chains, totalTokens: f.portfolio.tokens, chains: [{ tokens: f.portfolio.top_position_usd === null ? [] : [{ valueFiat: num(f.portfolio.top_position_usd) }] }] };
  }
  return { portfolio, defiByChain: chains };
}
/** `chains` cannot exceed `positions`; facts are normalised the same way for both sides. */
const normal = (f) => (f.liquidity ? { ...f, liquidity: f.liquidity.positions === 0 ? null : { ...f.liquidity, chains: Math.min(f.liquidity.chains, f.liquidity.positions) } } : f);

/**
 * Shares at which this version compares a binary quotient with a decimal
 * threshold. An exact tie can fall on either side there, so a difference at a
 * tie is a finding about the model, and one anywhere else is a failure.
 */
const TIES = ["0.4", "0.6", "0.8", "0.8005", "0.95"];
export const atTie = (f) => f.portfolio !== null && f.portfolio.top_position_usd !== null && TIES.some((t) => q(f.portfolio.top_position_usd).div(f.portfolio.total_usd).eq(t));

export async function compareUpstream(repo, options) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "dsi-upstream-")));
  try {
    try { execFileSync("tar", ["-x", "-C", root], { input: execFileSync("git", ["-C", repo, "archive", PIN.commit, "worker", "package.json"], { maxBuffer: 1 << 28, stdio: ["ignore", "pipe", "ignore"] }) }); } catch { return { status: "refused", reason: "commit_not_readable" }; }
    return await compareTree(root, options);
  } finally { rmSync(root, { recursive: true, force: true }); }
}
async function compareTree(root, { seed = "wallet-credit-upstream", n = 2000, examples = 5 } = {}) {
  if (!Number.isSafeInteger(n) || n < 1) return { status: "refused", reason: "case_count" };
  for (const [f, want] of Object.entries(PIN.files)) if (sha256Hex(readFileSync(join(root, f))) !== want) return { status: "refused", reason: `digest:${f}` };
  const mod = await import(pathToFileURL(join(root, "worker/lib/score.js")).href);
  const realFetch = globalThis.fetch, realNow = Date.now, mismatches = [], states = {};
  try {
    Date.now = () => NOW;
    const facts = sampleFacts(seed, n).map(normal);
    for (const f of facts) {
      globalThis.fetch = async (url) => {
        if (/etherscan/.test(new URL(url?.url ?? url).hostname)) return Response.json(f.age.days === null ? { status: "0", message: "No transactions found", result: [] } : { status: "1", message: "OK", result: [{ timeStamp: String((NOW - f.age.days * DAY) / 1000) }] });
        if (f.votes === null) return new Response("unavailable", { status: 503 }); return Response.json({ data: { votes: Array.from({ length: f.votes }, (_, i) => ({ id: String(i), space: { id: "s" } })) } }); };
      const env = f.age === null ? {} : { ETHERSCAN_API_KEY: "synthetic", DEFI_CACHE: { get: async () => (f.age.remembered ? { firstTxAt: NOW - f.age.days * DAY, chain: "c" } : null), put: async () => {} } };
      const u = await mod.computeWalletScore(env, "0x" + "0".repeat(40), toUpstream(f), { model: PIN.model, now: NOW }), e = referenceScore(f);
      const got = { state: u.scored === false ? "unscored" : "scored", score: u.score === null ? null : String(u.score), grade: u.score === null ? null : u.score_band, coverage: u.score === null ? null : q(String(u.coverage)).toString(), adjustments: (u.adjustments ?? []).map((a) => a.name), pillars: Object.fromEntries(Object.entries(u.pillars).map(([k, p]) => [k, p.real ? p.value : null])) };
      const want = { state: e.state, score: e.score, grade: e.grade, coverage: e.score === null ? null : e.coverage, adjustments: e.adjustments, pillars: e.pillars };
      states[got.grade ?? got.state] = (states[got.grade ?? got.state] ?? 0) + 1;
      if (digest(got) !== digest(want)) mismatches.push({ facts: f, got, want, tie: atTie(f) });
    }
    return { status: !mismatches.length ? "agrees" : mismatches.every((m) => m.tie) ? "agrees_except_exact_ties" : "differs", commit: PIN.commit, model: PIN.model, seed, cases: n, facts_digest: digest(facts), states, mismatches: mismatches.length, tie_cases: facts.filter(atTie).length, grade_changes: mismatches.filter((m) => m.got.grade !== m.want.grade).length, max_score_difference: Math.max(0, ...mismatches.map((m) => Math.abs(m.got.score - m.want.score))), examples: mismatches.slice(0, examples) };
  } finally { globalThis.fetch = realFetch; Date.now = realNow; }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (!process.argv[2]) { console.error("usage: node src/validation/upstream.mjs WEBSITE_CLONE"); process.exitCode = 2; }
  else { const r = await compareUpstream(process.argv[2], { n: Number(process.argv[3] ?? 2000) }); console.log(JSON.stringify(r, null, 2)); process.exitCode = r.status.startsWith("agrees") ? 0 : 1; }
}
