// Compares the website's coverage calculator with this reference, before and
// after website PR 1582.
//
//   DSI_WEBSITE_REPO=DIR node evaluation/network-coverage/upstream/compare.mjs
//
// It reads Git objects at the locked commits, checks their digests and writes
// nothing to the website. Exit 2 means that the comparison did not run.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { digest } from "../../../src/lib/canonical.mjs";
import { coverage } from "../coverage.mjs";
import { QUERY, row, snapshot, SOURCE } from "../generate.mjs";
import { SCHEMA } from "../snapshot.mjs";
import { runLimited, withPinned } from "./launch.mjs";

const here = dirname(fileURLToPath(import.meta.url));
export const LOCK = JSON.parse(readFileSync(join(here, "lock.json"), "utf8"));
/** The website's decision format, for the same scenarios as QUERY. */
const DECISION = { overrides: {}, family_by_home_chain: {}, supported_evm_home_chains: ["ethereum", "base", "arbitrum-one"], scenarios: [
  { id: "today", adds: [] }, { id: "any-evm", any_evm: true, adds: [] }, { id: "evm-bitcoin", any_evm: true, adds: ["utxo"] }, { id: "evm-solana", any_evm: true, adds: ["solana"] }] };

export const withUpstream = (repo, name, use) => withPinned(repo, LOCK.revisions[name].commit, { [LOCK.file]: LOCK.revisions[name].sha256 }, use);
export const runUpstream = (repo, name, jobs) => withUpstream(repo, name, (dir) => runLimited(join(here, "child.mjs"), [dir, LOCK.file], { read: [dir], input: JSON.stringify(jobs) }));

const COLS = "rank,coingecko_id,market_cap_usd,asset_type,home_chain,chain_family,retrieved_at_utc,source_url";
export const toCsv = (s) => [COLS, ...s.rows.map((r, i) => [i + 1, r.asset_id, r.market_cap.value, r.asset_class, r.home_network, r.family, SOURCE.retrieved_at, "synthetic://x"].join(","))].join("\n");

/** The exact value of a finite double, as [numerator, denominator]. */
export function exactDouble(x) { let e = 0; while (!Number.isInteger(x)) { x *= 2; e++; } return [BigInt(x), 1n << BigInt(e)]; }
const frac = (t) => t.split("/").map(BigInt);
/** |x - n/d| in parts per 10^18, rounded up. */
function gap(x, exact) { const [a, b] = exactDouble(x), [n, d] = frac(exact), t = a * d - n * b, abs = (t < 0n ? -t : t) * 10n ** 18n, m = b * d; return (abs + m - 1n) / m; }

const S = (rows) => ({ schema: SCHEMA, currency: "USD", sources: [SOURCE], rows });
const cap = (value) => ({ market_cap: { status: "observed", value } });
const pair = (over = {}, more = []) => S([row(1, cap("5")), row(2, { home_network: "bitcoin", family: "utxo", ...cap("3"), ...over }), ...more]);
/**
 * Hand-made inputs that cannot support the calculation. `edit` changes the CSV
 * of the two-asset snapshot (covered 5, not covered 3, so today = 5/8), and
 * `snapshot` states the same problem in this reference's format.
 */
export const DEFECTS = Object.freeze([
  { id: "blank_cap", edit: (c) => c.replace(",3,", ",,"), snapshot: pair(cap("")) },
  { id: "space_cap", edit: (c) => c.replace(",3,", ", ,"), snapshot: pair(cap(" ")) },
  { id: "negative_cap", edit: (c) => c.replace(",3,", ",-3,"), snapshot: pair(cap("-3")) },
  { id: "nan_cap", edit: (c) => c.replace(",3,", ",NaN,"), snapshot: pair(cap("NaN")) },
  { id: "infinite_cap", edit: (c) => c.replace(",3,", ",Infinity,"), snapshot: pair(cap("Infinity")) },
  { id: "hex_cap", edit: (c) => c.replace(",3,", ",0x10,"), snapshot: pair(cap("0x10")) },
  { id: "repeated_asset", edit: (c) => `${c}\n3,syn:asset-1,5,native_l1,ethereum,evm,${SOURCE.retrieved_at},synthetic://x`, snapshot: pair({}, [row(1, cap("5"))]) },
  { id: "same_asset_other_case", edit: (c) => `${c}\n3,SYN:Asset-1,5,native_l1,ethereum,evm,${SOURCE.retrieved_at},synthetic://x`, snapshot: pair({}, [row(1, { ...cap("5"), asset_id: "SYN:Asset-1" })]) },
  { id: "misspelled_class", edit: (c) => c.replace("3,native_l1", "3,Native_L1"), snapshot: pair({ asset_class: "Native_L1" }) },
  { id: "unknown_home_other_case", edit: (c) => c.replace("bitcoin,utxo", "Unknown,evm"), snapshot: pair({ home_network: "Unknown", family: "evm" }) },
  { id: "network_with_two_families", edit: (c) => `${c}\n3,syn:asset-3,8,native_l1,bitcoin,evm,${SOURCE.retrieved_at},synthetic://x`, snapshot: pair({}, [row(3, { ...cap("8"), home_network: "bitcoin", family: "evm" })]) },
  { id: "bad_retrieval_time", edit: (c) => c.replaceAll(SOURCE.retrieved_at, "yesterday"), snapshot: { ...pair(), sources: [{ ...SOURCE, retrieved_at: "yesterday" }] } },
  { id: "rank_contradicts_cap", edit: (c) => c.replace(",3,", ",300,"), snapshot: S([row(1, { ...cap("5"), rank: 1 }), row(2, { home_network: "bitcoin", family: "utxo", ...cap("300"), rank: 2 })]) },
  { id: "no_native_asset", edit: (c) => c.replaceAll("native_l1", "stablecoin"), snapshot: S([row(1, { asset_class: "stablecoin" })]) },
  { id: "zero_total", edit: (c) => c.replace(",3,", ",0,").replace(",5,", ",0,"), snapshot: S([row(1, cap("0")), row(2, cap("0"))]) },
  { id: "malformed_row", edit: (c) => `${c}\nprivate-marker,broken`, snapshot: S([row(1), "private-marker"]) },
]);
const judged = (r) => {
  if (r.crashed) return "crashed";
  if (r.refused) return r.repeats_input ? "refused_and_repeats_input" : "refused";
  const s = r.ok.native_assets.scenarios[0].cap_share;
  return typeof s === "number" ? `share ${Number(s.toFixed(6))}` : `share ${s === null ? "null" : s.nonfinite}`;
};
function own(s) {
  try { const r = coverage(s, QUERY), n = r.cohorts.native; return r.rank_conflicts.length ? `rank_conflict_listed, share ${Number(n.scenarios[0].share.decimal).toFixed(6)}` : n.status === "withheld" ? `withheld:${n.reason}` : `share ${n.scenarios[0].share.decimal}`; } catch (e) { return `refused:${e.code}`; }
}

export function compare(repo, { seed = "coverage-20261224", runs = 2000 } = {}) {
  const cases = Array.from({ length: runs }, (_, i) => snapshot(`${seed}:${i}`, 1 + (i % 40))), jobs = cases.map((s) => ({ csv: toCsv(s), decision: DECISION }));
  const ref = cases.map((s) => coverage(s, QUERY)), plain = toCsv(pair()), report = {};
  for (const name of Object.keys(LOCK.revisions)) {
    const got = runUpstream(repo, name, [...jobs, ...DEFECTS.map((d) => ({ csv: d.edit(plain), decision: DECISION })), { csv: plain, decision: DECISION }]);
    const t = { agree: 0, both_decline: 0, disagree: 0, only_reference_declines: 0, shares_compared: 0, largest_gap_e18: 0n };
    ref.forEach((r, i) => {
      const g = got[i], native = r.cohorts.native, all = r.cohorts.all;
      // The website reports both cohorts or neither. This reference decides each one alone.
      if (native.status !== "computed" || all.status !== "computed") { if (g.crashed) { t.disagree++; return; } t[g.refused ? "both_decline" : "only_reference_declines"]++; return; }
      let ok = Boolean(g.ok);
      if (ok) for (const [mine, theirs] of [[native, g.ok.native_assets], [all, g.ok.all_top_n]]) mine.scenarios.forEach((s, k) => {
        const u = theirs.scenarios[k], d = gap(u.cap_share, s.share.exact);
        t.shares_compared++; if (d > t.largest_gap_e18) t.largest_gap_e18 = d;
        if (d > 10n ** 6n || u.entities !== s.assets || theirs.n !== mine.assets) ok = false; // 10^-12
      });
      t[ok ? "agree" : "disagree"]++;
    });
    report[name] = { ...t, largest_gap_e18: t.largest_gap_e18.toString(), valid_pair: judged(got.at(-1)), defects: Object.fromEntries(DEFECTS.map((d, i) => [d.id, judged(got[runs + i])])) };
  }
  const body = { schema: "dsi.coverage-upstream-comparison/1", lock: digest(LOCK), seed, runs, input_digest: digest(jobs), reference: { valid_pair: own(pair()), defects: Object.fromEntries(DEFECTS.map((d) => [d.id, own(d.snapshot)])) }, upstream: report };
  return { ...body, digest: digest(body) };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (!process.env.DSI_WEBSITE_REPO) { console.error("not run: set DSI_WEBSITE_REPO to a clone of the website that has both locked commits"); process.exit(2); }
  try { const r = compare(process.env.DSI_WEBSITE_REPO); console.log(JSON.stringify(r, null, 2)); process.exitCode = Object.values(r.upstream).some((u) => u.disagree) ? 1 : 0; } catch (e) { console.error(`not run: ${e.message}`); process.exit(2); }
}
