// Re-tests the differences reported with model PR 52 against the pinned
// website modules, using the references in this directory and no code from that PR.
//
//   DSI_WEBSITE_REPO=DIR node evaluation/network-coverage/verification/compare.mjs [current|before]
//
// Exit 1: a result that no stated rule explains. Exit 2: the comparison did not run.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { digest } from "../../../src/lib/canonical.mjs";
import { prng } from "../generate.mjs";
import { runLimited, withPinned } from "../upstream/launch.mjs";
import { RAY, WAD, account, exact } from "./aave.mjs";
import { current, forkState } from "./history.mjs";

const here = dirname(fileURLToPath(import.meta.url)), lock = (name) => JSON.parse(readFileSync(join(here, name), "utf8"));
/** `before` is the revision of the first report. `current` is website main on 2026-12-26. */
const LOCKS = { before: lock("lock.json"), current: lock("lock.current.json") };
const ONE = 100_000_000n;

const runUpstream = (repo, LOCK, jobs) => withPinned(repo, LOCK.commit, LOCK.files, (dir) => runLimited(join(here, "child.mjs"), [dir], { read: [dir], input: JSON.stringify(jobs) }));

export const leg = (side, scaled, lt, over = {}) => ({ side, scaled: BigInt(scaled), index: RAY, decimals: 8, price: ONE, ...(side === "collateral" ? { lt } : {}), ...over });
function manifest(legs) {
  const m = { schema: "aave-replay-manifest/1", chain_id: 1, market: "synthetic", pool: "p", addresses_provider: "a", abi: { digest: "x" }, implementation: { id: "synthetic", code_hash: "x", valid_from_block: 0, valid_to_block: 9 }, reserves: {}, oracle_rounds: {}, governance: [], events: [], reads: [], headers: { 1: "h1", 2: "h2" }, cutoff: { block: 2, hash: "h2" }, ranges: [[2, 2]], start_state: { block: 1, hash: "h1", available: true, indices: {}, accounts: { a: {} } } };
  legs.forEach((l, i) => {
    const k = `r${i}`, x = String(l.index);
    m.reserves[k] = { asset_mode: "standard", decimals: l.decimals, lt_bps: l.lt ?? 0 }; m.start_state.indices[k] = { liquidity_index: x, variable_borrow_index: x }; m.oracle_rounds[k] = { price: String(l.price), block: 1 };
    m.start_state.accounts.a[k] = l.side === "debt" ? { scaled_debt: String(l.scaled) } : { scaled_supply: String(l.scaled), collateral: l.enabled !== false };
  });
  return m;
}
const dec = (units, places) => { const t = String(units).padStart(places + 1, "0"); return places ? `${t.slice(0, -places)}.${t.slice(-places)}` : t; };
const plain = (legs, more = {}) => ({ legs: legs.map((l, i) => ({ id: `l${i}`, side: l.side, amount: dec(l.scaled, l.decimals), price: dec(l.price, 8), price_status: "observed", ...(l.side === "collateral" ? { lt_bps: l.lt } : {}) })), ...more });

/** Debts are placed next to the liquidation boundary, where a rounding rule can change the answer. */
export function boundaryAccount(r, { zero = true, plainUnits = false } = {}) {
  const legs = Array.from({ length: r.int(1, 4) }, () => leg("collateral", r.int(1, 10 ** r.int(1, 13)), zero && r.int(1, 5) === 1 ? 0 : r.int(1, 9900), plainUnits ? {} : { index: RAY + BigInt(r.int(0, 2 ** 45)) * 10n ** 12n, decimals: r.pick([0, 6, 8, 18]), price: BigInt(r.int(1, 10 ** 12)) }));
  for (const l of legs) if (l.decimals === 18) l.scaled *= 10n ** 10n;
  const e = exact([...legs, leg("debt", 1)]), near = e.weighted / e.debt + BigInt(r.int(-2, 2));
  return [...legs, leg("debt", near > 0n ? near : 1n)];
}
const header = (n, h, p) => ({ number: n, hash: h, parentHash: p });
export function forkCase(r) {
  const from = 100, tip = from + r.int(2, 8), split = r.int(from, tip), head = r.int(Math.max(from + 1, split), tip + 2), ours = [], theirs = [];
  for (let n = from; n <= tip; n++) ours.push(header(n, `a${n}`, `a${n - 1}`));
  for (let n = from; n <= head; n++) theirs.push(n <= split ? header(n, `a${n}`, `a${n - 1}`) : header(n, `b${n}`, n === split + 1 ? `a${split}` : `b${n - 1}`));
  return { stored: ours, incoming: theirs.at(-1), source: theirs, finalized: r.int(from, tip) };
}
const KIND = { none: "same", shallow_reorg: "replaced", finalized_conflict: "finalized_replaced", unknown_ancestor: "unknown" };
const held = [header(100, "a100", "g"), header(101, "a101", "a100"), header(102, "a102", "a101")];
const fork = (incoming, source, finalized) => ({ stored: held, incoming, source, finalized });
const b102 = header(102, "b102", "a101"), envelope = { evidence_type: "market_feed", sub_kind: "spot_price", source_id: "synthetic", subject_id: "x", dataset: "price", licence_id: "synthetic", raw_ref: null, status: "observed", observed_at: "2025-12-31T23:59:00Z", unit: "usd", venue: "synthetic", locator: "GET synthetic.invalid/x" };
const feed = (...xs) => ({ envelope, deliveries: xs.map(([value, s]) => ({ value, ingested_at: `2026-01-01T00:00:0${s}Z` })) });

const zeroLeg = [leg("collateral", 100n * ONE, 8000), leg("collateral", 2_000_000n * ONE, 0), leg("debt", 10n * ONE)];
const tie = [leg("collateral", 1, 5000), leg("collateral", 2, 5001), leg("debt", 1)];
/** One small input per question. `ref` is what the named rules require, `site` is what the first revision gives, and `now` what the current one gives where it changed. */
export const MINIMAL = Object.freeze([
  { id: "zero_threshold_replay", site: "0", now: "8000000000000000000", job: ["lending", manifest(zeroLeg)], ref: () => account(zeroLeg, "v3.0").hf.toString(), got: (o) => o.health_factor_wad },
  { id: "zero_threshold_position", site: "0", job: ["position", plain(zeroLeg)], ref: () => account(zeroLeg, "v3.0").hf.toString(), got: (o) => o.health_factor.protocol_wad },
  { id: "truncated_average_replay", site: "2000000000000000000", job: ["lending", manifest(tie)], ref: () => account(tie, "v3.0").hf.toString(), got: (o) => o.health_factor_wad },
  { id: "observed_with_zero_threshold_shock", site: "computed", now: "invalid_input", job: ["position", plain([leg("collateral", ONE, 8000), leg("debt", ONE)], { basis: "observed", shocks: { lt_bps: 0 } })], ref: () => "invalid_input", got: (o) => o.outcome },
  { id: "threshold_shock_above_one", site: "computed", now: "invalid_input", job: ["position", plain([leg("collateral", ONE, 8000), leg("debt", ONE)], { basis: "hypothetical", shocks: { lt_bps: 20_000 } })], ref: () => "invalid_input", got: (o) => o.outcome },
  { id: "debt_below_one_base_unit", site: "error: Division by zero", now: "computed", job: ["position", plain([leg("collateral", ONE, 8000), leg("debt", 1, 0, { decimals: 9 })])], ref: () => "computed", got: (o) => o.outcome },
  { id: "same_height_replacement", site: "same", now: "replaced", job: ["fork", fork(b102, [held[0], held[1], b102], 100)], got: (o) => KIND[o.kind] },
  { id: "same_height_replacement_finalized", site: "same", now: "finalized_replaced", job: ["fork", fork(b102, [held[0], held[1], b102], 102)], got: (o) => KIND[o.kind] },
  { id: "lower_height_replacement_finalized", site: "same", now: "finalized_replaced", job: ["fork", fork(header(101, "b101", "a100"), [held[0], header(101, "b101", "a100")], 101)], got: (o) => KIND[o.kind] },
  { id: "next_block_reveals_replacement", site: "replaced", job: ["fork", fork(header(103, "b103", "b102"), [held[0], held[1], b102, header(103, "b103", "b102")], 100)], got: (o) => KIND[o.kind] },
  { id: "next_block_reveals_finalized", site: "finalized_replaced", job: ["fork", fork(header(103, "b103", "b102"), [held[0], held[1], b102, header(103, "b103", "b102")], 102)], got: (o) => KIND[o.kind] },
  { id: "old_value_returns_later", site: "latest 100", job: ["ingest", feed(["100", 1], ["101", 2], ["100", 3])], ref: () => current([["100", 1], ["101", 2], ["100", 3]].map(([value, known]) => ({ value, known })), 9).status, got: (o) => `latest ${o.latest}` },
]);
const forkFull = (c) => { const by = new Map(c.source.map((h) => [h.number, h])); return forkState({ stored: c.stored, source: (n) => by.get(n) ?? null, head: c.incoming.number, finalized: c.finalized }); };
const forkRef = (c) => forkFull(c).kind;

/** The recommended correction for the position module, tried on its input: zero-threshold collateral is left out before the average, as releases before v3.6 do. */
const corrected = (legs) => legs.filter((l) => l.lt !== 0);

export function verify(repo, { seed = "verify-20261224", runs = 2000, revision = "before" } = {}) {
  const LOCK = LOCKS[revision], then = revision === "before";
  const make = (k, f) => Array.from({ length: runs }, (_, i) => f(prng(`${seed}:${k}:${i}`)));
  const A = make("lending", boundaryAccount), P = make("position", (r) => boundaryAccount(r, { plainUnits: true })), F = make("fork", forkCase);
  const jobs = [...MINIMAL.map((m) => m.job), ...A.map((l) => ["lending", manifest(l)]), ...P.map((l) => ["position", plain(l)]), ...F.map((c) => ["fork", c]), ...P.map((l) => ["position", plain(corrected(l))])], out = runUpstream(repo, LOCK, jobs), t = {};
  let at = 0;
  const count = (area, k) => { (t[area] ??= {})[k] = (t[area][k] ?? 0) + 1; };
  const minimal = Object.fromEntries(MINIMAL.map((m) => { const o = out[at++]; return [m.id, { reference: m.ref ? m.ref() : forkRef(m.job[1]), website: o.ok ? String(m.got(o.ok)) : `error: ${o.error}` }]; }));
  // The stated rule: a zero-threshold leg joins the average, with V3.0 rounding.
  // Threshold 1 makes the reference count the leg's value; the real threshold then weighs it.
  const predict = (legs) => {
    if (!legs.some((l) => l.lt === 0)) return account(legs, "v3.0").hf;
    const old = legs.map((l) => (l.lt === 0 ? { ...l, lt: 1 } : l)), values = old.filter((l) => l.side === "collateral").map((l) => account([l, leg("debt", 1)], "v3.0").collateral), lts = legs.filter((l) => l.side === "collateral").map((l) => BigInt(l.lt));
    const sum = values.reduce((a, v) => a + v, 0n), debt = account(old, "v3.0").debt; if (debt === 0n) return null;
    const avg = sum === 0n ? 0n : values.reduce((a, v, i) => a + v * lts[i], 0n) / sum;
    return (((sum * avg + 5000n) / 10_000n) * WAD + debt / 2n) / debt;
  };
  const text = (x) => (x === null ? null : x.toString());
  /** Since the fix, the replay module leaves a zero threshold out, as V3.0 does. */
  const averagesZero = (area) => then || area === "position";
  const judge = (area, legs, hf) => {
    const a = account(legs, "v3.0"), b = account(legs, "v3.7");
    if (hf !== text(averagesZero(area) ? predict(legs) : a.hf)) return count(area, "unexplained");
    count(area, hf === text(a.hf) ? "equals_v3.0" : "zero_threshold_averaged_in");
    if ((hf !== null && BigInt(hf) < WAD) !== a.liquidatable) count(area, "verdict_differs_from_v3.0");
    if (a.liquidatable !== b.liquidatable) count(area, "v3.0_and_v3.7_verdicts_differ");
  };
  for (const legs of A) { const o = out[at++]; if (o.ok) judge("lending", legs, o.ok.health_factor_wad); else count("lending", "unexplained"); }
  for (const legs of P) {
    const o = out[at++]; if (o.ok?.outcome !== "computed") { count("position", "unexplained"); continue; }
    const e = exact(legs), want = e.weighted < e.debt ? "below" : e.weighted > e.debt ? "above" : "at";
    count("position", o.ok.relation === want || (want === "at" && !["below", "above"].includes(o.ok.relation)) ? "relation_is_exact" : "unexplained"); judge("position", legs, o.ok.health_factor.protocol_wad);
  }
  for (const c of F) {
    const o = out[at++], full = forkFull(c), want = full.kind, got = KIND[o.ok?.kind];
    if (got === want) count("fork", "same"); 
    // The incoming header is one we hold, and the source has nothing above it. The function is not told that, so it cannot know.
    else if (got === "same" && c.incoming.hash === `a${c.incoming.number}`) count("fork", then ? `missed_${want}_at_or_above_incoming` : `source_went_back_to_a_held_block_${want}`);
    else count("fork", then && got === "same" && full.first_replaced >= c.incoming.number ? `missed_${want}_at_or_above_incoming` : "unexplained");
  }
  for (const legs of P) count("position_with_the_correction", out[at++].ok?.health_factor?.protocol_wad === text(account(legs, "v3.0").hf) ? "equals_v3.0" : "unexplained");
  const body = { schema: "dsi.coverage-verification/1", commit: LOCK.commit, seed, runs, input_digest: digest(jobs), minimal, generated: t };
  return { ...body, unexplained: Object.values(t).reduce((a, x) => a + (x.unexplained ?? 0), 0) + MINIMAL.filter((m) => minimal[m.id].website !== (then ? m.site : m.now ?? m.site)).length, digest: digest(body) };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (!process.env.DSI_WEBSITE_REPO) { console.error("not run: set DSI_WEBSITE_REPO to a clone of the website that has the locked commit"); process.exit(2); }
  try { const r = verify(process.env.DSI_WEBSITE_REPO, { revision: process.argv[2] ?? "current" }); console.log(JSON.stringify(r, null, 2)); process.exitCode = r.unexplained ? 1 : 0; } catch (e) { console.error(`not run: ${e.message}`); process.exit(2); }
}
