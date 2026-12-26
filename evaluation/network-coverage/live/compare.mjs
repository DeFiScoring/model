// Checks the lending readers that the product serves, at a pinned revision.
//
//   DSI_WEBSITE_REPO=DIR node evaluation/network-coverage/live/compare.mjs [current|before]
//
// All chain answers are invented. A case shows what the code does with an
// answer. It does not show that a user met it. Exit 1: a result changed from
// what is recorded here. Exit 2: the comparison did not run.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { digest } from "../../../src/lib/canonical.mjs";
import * as comet from "../../../src/domain/lending/comet.mjs";
import * as blue from "../../../src/domain/lending/morpho.mjs";
import { WAD } from "../../../src/domain/lending/fixed.mjs";
import { prng } from "../generate.mjs";
import { runLimited, withPinned } from "../upstream/launch.mjs";

const here = dirname(fileURLToPath(import.meta.url)), lock = (name) => JSON.parse(readFileSync(join(here, name), "utf8"));
/** `before` is website main of 2026-12-25, where the gaps were found. `current` is main of 2026-12-26. */
const LOCKS = { before: lock("lock.json"), current: lock("lock.current.json") };
const USER = "ab".repeat(20).padStart(64, "0");
// Public contract addresses from the website's registry, for Ethereum and Base.
const COMET = "0xc3d688b66703497daa19211eedff47f25384cdc3", AAVE = { ethereum: "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2", base: "0xa238dd80c259a72e81d7e4664a9801593f98d1c5" }, BLUE = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb";
const word = (n) => BigInt.asUintN(256, BigInt(n)).toString(16).padStart(64, "0"), words = (...ns) => `0x${ns.map(word).join("")}`;
const addr = (n) => BigInt(`0x${"c".repeat(36)}${n.toString(16).padStart(4, "0")}`);
const E8 = 100_000_000n, USDC = 1_000_000n;

/** A Comet market with this account in it. Everything is readable unless a case removes an answer. */
function cometReads({ principal, borrowIndex, base, assets }) {
  const r = {}, set = (data, v) => { r[`${COMET}:${data}`] = v; }, a = comet.account({ principal, borrowIndex, base, assets });
  set(`0xdc4abafd${USER}`, words(-principal, 0, 0, 0, 0)); set(`0x374c49b4${USER}`, words(a.debt)); set("0xe7dad6bd", words(addr(0xfeed))); set(`0x41976e09${word(addr(0xfeed))}`, words(base.price)); set("0xa46fe83b", words(assets.length));
  assets.forEach((x, i) => {
    set(`0xc8c7fe6b${word(i)}`, words(i, addr(i + 1), addr(i + 0x100), x.scale, x.borrowFactor, x.liquidateFactor, x.liquidationFactor, 0));
    set(`0x2b92a07d${USER}${word(addr(i + 1))}`, words(x.balance, 0)); set(`0x41976e09${word(addr(i + 0x100))}`, words(x.price));
  });
  set(`0x042e02cf${USER}`, words(a.liquidatable ? 1 : 0));
  return r;
}
const aaveReads = (chain, collateral, debt, hf) => ({ [`${AAVE[chain]}:0xbf92857c${USER}`]: words(collateral, debt, 0, 8000, 7500, hf) });
const asset = (over = {}) => ({ balance: WAD, price: 1000n * E8, scale: WAD, borrowFactor: (85n * WAD) / 100n, liquidateFactor: (90n * WAD) / 100n, liquidationFactor: (95n * WAD) / 100n, ...over });
/** Debt 1,000 and two collaterals of 1,000 at 90%, so the reference health factor is 1.8. */
const TWO = Object.freeze({ principal: 1000n * USDC, borrowIndex: comet.INDEX_SCALE, base: { price: E8, scale: USDC }, assets: [asset(), asset()] });
const without = (reads, ...keys) => ({ ...reads, ...Object.fromEntries(keys.map((k) => [`${COMET}:${k}`, null])) });
const KEY = { balance: `0x2b92a07d${USER}${word(addr(2))}`, prices: [0x100, 0x101].map((n) => `0x41976e09${word(addr(n))}`), info: `0xc8c7fe6b${word(1)}`, count: "0xa46fe83b" };
const ID = `0x${"1d".repeat(32)}`, LOGS = [{ topics: ["0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43", ID, `0x${USER}`] }];
/** One Morpho market where this account borrowed. A price of null means that the oracle read failed. */
function blueReads({ shares, collateral }, m, price) {
  const id = ID.slice(2), at = (d, v) => [`${BLUE}:${d}`, v];
  return Object.fromEntries([at(`0x93c52062${id}${USER}`, words(0, shares, collateral)), at(`0x5c60e39a${id}`, words(0, 0, m.borrowAssets, m.borrowShares, 0, 0)), at(`0x2c3c9157${id}`, words(1, 2, addr(0xacc), 0, m.lltv)), [`0x${addr(0xacc).toString(16)}:0xa035b1fe`, price === null ? null : words(price)]]);
}
const full = cometReads(TWO), book = { borrowAssets: 1000n * USDC, borrowShares: 1000n * USDC * 1_000_000n, lltv: (80n * WAD) / 100n }, mine = { shares: 100n * USDC * 1_000_000n, collateral: WAD };
const PRICE = 150n * 10n ** 24n; // 150 loan units (6 decimals) for one collateral unit (18 decimals)
const read = (reads, logs = []) => ({ what: "read", reads, logs }), alert = (reads) => ({ what: "alert", reads }), state = (reads, snapshot) => ({ what: "alert_state", reads, snapshot });
const hf = (x) => (typeof x === "number" ? Number(x.toPrecision(12)) : x ?? null);
const seen = (p) => ({ position: p.hasPosition, hf: hf(p.healthFactor), ...(p.unknown ? { unknown: true } : {}) });

const page = (x) => ({ band: x.band, complete: x.complete, partial_score: x.partial });
/** Two Morpho markets with a debt. The second one is worse, and none of its three reads answers. */
const ID2 = `0x${"2e".repeat(32)}`, TWO_LOGS = [...LOGS, { topics: [LOGS[0].topics[0], ID2, `0x${USER}`] }];
const secondUnread = Object.fromEntries([`0x93c52062${ID2.slice(2)}${USER}`, `0x5c60e39a${ID2.slice(2)}`, `0x2c3c9157${ID2.slice(2)}`].map((k) => [`${BLUE}:${k}`, null]));
const AT_LIMIT = cometReads({ ...TWO, principal: 1790n * USDC }), HEALTHY = aaveReads("ethereum", 300n * E8, 80n * E8, 3n * WAD);

/** `site` is what the first revision gives, `now` what the current one gives where it changed. `want` is what the inputs support. */
export const CASES = Object.freeze([
  { id: "compound_complete", steps: [read(full)], got: ([x]) => ({ ...seen(x.compound), band: x.band }), want: { position: true, hf: 1.8, band: "caution" } },
  { id: "compound_balance_unread", steps: [read(without(full, KEY.balance))], got: ([x]) => ({ ...seen(x.compound), marked_read: x.compound.collateralRead, contract_says_liquidatable: x.compound.isLiquidatable, band: x.band, pillar: x.pillar.value }), want: "undetermined: one collateral balance is unknown", site: { position: true, hf: 0.9, marked_read: true, contract_says_liquidatable: false, band: "liquidatable", pillar: 0 }, now: { position: true, hf: null, marked_read: false, contract_says_liquidatable: null, band: "unknown", pillar: 50 } },
  { id: "compound_price_unread", steps: [read(without(full, KEY.prices[1]))], got: ([x]) => ({ ...seen(x.compound), marked_read: x.compound.collateralRead, band: x.band, pillar: x.pillar.value }), want: "undetermined: one collateral price is unknown", site: { position: true, hf: 0.9, marked_read: true, band: "liquidatable", pillar: 0 }, now: { position: true, hf: null, marked_read: false, band: "unknown", pillar: 50 } },
  { id: "compound_all_prices_unread", steps: [read(without(full, ...KEY.prices))], got: ([x]) => ({ ...seen(x.compound), band: x.band, pillar: x.pillar.value }), want: "undetermined, with debt", site: { position: true, hf: null, band: "no-debt", pillar: 50 }, now: { position: true, hf: null, band: "unknown", pillar: 50 } },
  { id: "compound_asset_list_unread", steps: [read(without(full, KEY.count))], got: ([x]) => ({ ...seen(x.compound), marked_read: x.compound.collateralRead, band: x.band }), want: "undetermined, with debt", site: { position: true, hf: null, marked_read: false, band: "no-debt" }, now: { position: true, hf: null, marked_read: false, band: "unknown" } },
  { id: "compound_partial_list_is_kept", steps: [read(without(full, KEY.info)), read(full)], got: ([a, b]) => ({ first: hf(a.compound.healthFactor), after_recovery: hf(b.compound.healthFactor), kept_assets: b.kept?.assets, kept_days: b.kept?.seconds / 86400 }), want: "1.8 after the read works again", site: { first: 0.9, after_recovery: 0.9, kept_assets: 1, kept_days: 7 }, now: { first: null, after_recovery: 1.8, kept_assets: 2, kept_days: 7 } },
  { id: "compound_account_unread", steps: [read(without(full, `0xdc4abafd${USER}`, `0x374c49b4${USER}`, `0x70a08231${USER}`))], got: ([x]) => ({ ...seen(x.compound), pillar_real: x.pillar.real, says_none_found: /positions found/.test(x.pillar.text), band: x.band }), want: "unknown", site: { position: false, hf: null, pillar_real: false, says_none_found: true, band: "no-debt" }, now: { position: false, hf: null, pillar_real: false, says_none_found: true, band: "unknown" } },
  { id: "aave_account_unread", steps: [read({ [`${AAVE.ethereum}:0xbf92857c${USER}`]: null })], got: ([x]) => ({ ...seen(x.aave), pillar_real: x.pillar.real, says_none_found: /positions found/.test(x.pillar.text), band: x.band }), want: "unknown", site: { position: false, hf: null, pillar_real: false, says_none_found: true, band: "no-debt" }, now: { position: false, hf: null, pillar_real: false, says_none_found: true, band: "unknown" } },
  { id: "morpho_complete", steps: [read(blueReads(mine, book, PRICE), LOGS)], got: ([x]) => ({ ...seen(x.morpho), band: x.band }), want: { position: true, hf: 1.2, band: "risky" } },
  { id: "morpho_price_unread", steps: [read(blueReads(mine, book, null), LOGS)], got: ([x]) => ({ ...seen(x.morpho), markets_with_debt: x.morpho.marketsWithDebt, pillar_real: x.pillar.real, says_none_found: /positions found/.test(x.pillar.text) }), want: "undetermined, with debt", site: { position: false, hf: null, markets_with_debt: 1, pillar_real: false, says_none_found: true }, now: { position: true, hf: null, markets_with_debt: 1, pillar_real: true, says_none_found: false } },
  { id: "morpho_search_fails", steps: [read({}, null)], got: ([x]) => seen(x.morpho), want: { position: false, hf: null, unknown: true } },
  { id: "alert_all_unread", steps: [alert({ [`${AAVE.ethereum}:0xbf92857c${USER}`]: null })], got: ([x]) => ({ source: x.source, stored: x.stored }), want: { source: "unknown", stored: null } },
  { id: "alert_compound_unread", steps: [alert(without({}, `0xdc4abafd${USER}`, `0x374c49b4${USER}`, `0x70a08231${USER}`)), alert(cometReads({ ...TWO, principal: 1790n * USDC }))], got: ([a, b]) => ({ first: a.source, stored: JSON.parse(a.stored?.value ?? "null")?.positions?.length ?? null, hours: a.stored?.seconds / 3600, after_recovery: hf(b.healthFactor) }), want: "unknown, nothing stored, then 1.0056", site: { first: "live", stored: 0, hours: 1, after_recovery: null }, now: { first: "unknown", stored: null, hours: null, after_recovery: 1.00558659218 } },
  { id: "alert_one_chain_unread", steps: [alert({ ...aaveReads("ethereum", 300n * E8, 80n * E8, 3n * WAD), [`${AAVE.base}:0xbf92857c${USER}`]: null }), alert({ ...aaveReads("ethereum", 300n * E8, 80n * E8, 3n * WAD), ...aaveReads("base", 300n * E8, 238n * E8, (1008n * WAD) / 1000n) })], got: ([a, b]) => ({ first: a.source, first_hf: hf(a.healthFactor), hours: a.stored?.seconds / 3600, after_recovery: hf(b.healthFactor) }), want: "partial at first, then 1.008", site: { first: "live", first_hf: 3, hours: 6, after_recovery: 3 }, now: { first: "live", first_hf: 3, hours: null, after_recovery: 1.008 } },
  { id: "page_says_what_is_missing", steps: [read(without(full, KEY.balance)), read(blueReads(mine, book, null), LOGS), read({ [`${AAVE.ethereum}:0xbf92857c${USER}`]: null })], got: (xs) => xs.map(page), want: "unknown, incomplete, and a partial score in all three", site: [{ band: "liquidatable", complete: null, partial_score: false }, { band: "no-debt", complete: null, partial_score: false }, { band: "no-debt", complete: null, partial_score: false }], now: [{ band: "unknown", complete: false, partial_score: true }, { band: "unknown", complete: false, partial_score: true }, { band: "unknown", complete: false, partial_score: true }] },
  { id: "short_answer", steps: [read({ [`${AAVE.ethereum}:0xbf92857c${USER}`]: "0x00" })], got: ([x]) => page(x), want: { band: "unknown", complete: false, partial_score: true }, site: { band: "no-debt", complete: null, partial_score: false }, now: { band: "unknown", complete: false, partial_score: true } },
  { id: "compound_contract_verdict_stands_alone", steps: [read(without(cometReads({ ...TWO, principal: 1900n * USDC }), KEY.balance))], got: ([x]) => ({ hf: hf(x.compound.healthFactor), marked_read: x.compound.collateralRead, ...page(x) }), want: { hf: 0.99, marked_read: false, band: "liquidatable", complete: false, partial_score: true }, site: { hf: 0.473684210526, marked_read: true, band: "liquidatable", complete: null, partial_score: false }, now: { hf: 0.99, marked_read: false, band: "liquidatable", complete: false, partial_score: true } },
  { id: "morpho_second_market_unread", steps: [read({ ...blueReads(mine, book, PRICE), ...secondUnread }, TWO_LOGS)], got: ([x]) => ({ hf: hf(x.morpho.healthFactor), ...page(x) }), want: { hf: 1.2, band: "risky", complete: false, partial_score: true }, site: { hf: 1.2, band: "risky", complete: null, partial_score: false }, now: { hf: 1.2, band: "risky", complete: false, partial_score: true } },
  { id: "morpho_node_answers_for_the_explorer", steps: [{ ...read(blueReads(mine, book, PRICE), null), node_logs: LOGS }], got: ([x]) => seen(x.morpho), want: { position: true, hf: 1.2 }, site: { position: false, hf: null, unknown: true }, now: { position: true, hf: 1.2 } },
  { id: "alert_state_complete", steps: [state(AT_LIMIT, 1.02)], got: ([x]) => ({ hf: hf(x.health?.healthFactor), source: x.health?.source ?? null }), want: { hf: 1.00558659218, source: "live" } },
  { id: "alert_state_nothing_answers", steps: [state({ [`${AAVE.ethereum}:0xbf92857c${USER}`]: null }, 1.02)], got: ([x]) => ({ hf: hf(x.health?.healthFactor), source: x.health?.source ?? null }), want: { hf: 1.02, source: "snapshot" } },
  { id: "alert_state_collateral_unread", steps: [state(without(AT_LIMIT, KEY.balance), 1.02)], got: ([x]) => ({ hf: hf(x.health?.healthFactor), source: x.health?.source ?? null }), want: { hf: 1.02, source: "snapshot" }, site: { hf: 0.502793296089, source: "live" }, now: { hf: 1.02, source: "snapshot" } },
  { id: "alert_state_healthy_chain_hides_the_unread_one", steps: [state({ ...HEALTHY, ...without(AT_LIMIT, KEY.balance) }, 1.02)], got: ([x]) => ({ hf: hf(x.health?.healthFactor), source: x.health?.source ?? null, ...(x.health?.partial ? { partial: true } : {}), fires: x.rule.fire, reason: x.rule.reason }), want: "partial: 3 on one market, unknown on the other", site: { hf: 0.502793296089, source: "live", fires: true, reason: "liquidation_risk_hf_0.503" }, now: { hf: 3, source: "live", partial: true, fires: false, reason: "not_ready:partial_health_factor" } },
]);

/** Morpho health against the reference that rounds as the contract does and first adds the interest since the last update. */
function morphoCase(r) {
  const borrowAssets = BigInt(r.int(1, 10 ** 9)) * BigInt(10 ** r.int(0, 6)), lltv = (BigInt(r.pick([385, 625, 770, 860, 915, 945])) * WAD) / 1000n, market = { borrowAssets, borrowShares: borrowAssets * 1_000_000n - (borrowAssets * 1_000_000n * BigInt(r.int(0, 200))) / 1000n, lltv };
  const shares = market.borrowShares / BigInt(r.int(1, 50)) + 1n, rate = BigInt(r.int(0, 8 * 10 ** 9)), seconds = BigInt(r.pick([0, 12, 3600, 86400, 604800])), price = BigInt(r.int(1, 10 ** 9)) * 10n ** 21n, now = blue.accrue(market, rate, seconds);
  const debt = blue.toAssetsUp(shares, now), need = (debt * WAD) / lltv, collateral = (need * blue.PRICE_SCALE) / price + BigInt(r.int(-3, 3));
  return { shares, collateral: collateral > 0n ? collateral : 1n, market, rate, seconds, price, now };
}

export function compare(repo, { seed = "live-20261225", runs = 2000, revision = "current" } = {}) {
  const LOCK = LOCKS[revision], expected = (c) => (revision === "current" ? c.now : undefined) ?? c.site ?? c.want;
  const M = Array.from({ length: runs }, (_, i) => morphoCase(prng(`${seed}:morpho:${i}`)));
  const jobs = [...CASES.map((c) => ["read", { steps: c.steps }]), ...M.map((c) => ["morpho", { collateral: String(c.collateral), borrowShares: String(c.shares), totalBorrowAssets: String(c.market.borrowAssets), totalBorrowShares: String(c.market.borrowShares), lltv: String(c.market.lltv), price: String(c.price) }])];
  const out = withPinned(repo, LOCK.commit, LOCK.files, (dir) => runLimited(join(here, "child.mjs"), [dir], { read: [dir], input: JSON.stringify(jobs) }));
  const cases = Object.fromEntries(CASES.map((c, i) => [c.id, out[i].ok ? { website: JSON.parse(JSON.stringify(c.got(out[i].ok))), reference: c.want } : { error: out[i].error }]));
  const t = { same_verdict: 0, website_safe_contract_liquidatable: 0, website_liquidatable_contract_safe: 0, of_those_without_interest: 0, unexplained: 0 }, over = {};
  M.forEach((c, i) => {
    const site = out[CASES.length + i].ok?.hf, want = blue.position(c, c.now, c.price).liquidatable;
    if (typeof site !== "number") { t.unexplained++; return; }
    const q = blue.position(c, c.now, c.price).health, ppm = Math.round((site * Number(q.denominator) / Number(q.numerator) - 1) * 1e6);
    if (q.numerator > 10n ** 9n) over[c.seconds] = Math.max(over[c.seconds] ?? 0, ppm);
    if (site < 1 === want) { t.same_verdict++; return; }
    t[want ? "website_safe_contract_liquidatable" : "website_liquidatable_contract_safe"]++;
    if (c.seconds === 0n || c.rate === 0n) t.of_those_without_interest++;
  });
  const changed = CASES.filter((c) => JSON.stringify(cases[c.id].website) !== JSON.stringify(expected(c))).map((c) => c.id);
  const body = { schema: "dsi.live-lending-check/1", commit: LOCK.commit, seed, runs, input_digest: digest(jobs), cases, morpho_boundary: t, morpho_largest_overstatement_ppm_by_seconds_since_update: over };
  return { ...body, changed, digest: digest(body) };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  if (!process.env.DSI_WEBSITE_REPO) { console.error("not run: set DSI_WEBSITE_REPO to a clone of the website that has the locked commit"); process.exit(2); }
  try { const r = compare(process.env.DSI_WEBSITE_REPO, { revision: process.argv[2] ?? "current" }); console.log(JSON.stringify(r, null, 2)); process.exitCode = r.changed.length || r.morpho_boundary.unexplained ? 1 : 0; } catch (e) { console.error(`not run: ${e.message}`); process.exit(2); }
}
