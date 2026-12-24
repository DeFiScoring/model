// Compares DSI's reconstructions with the pinned website modules.
//
//   DSI_WEBSITE_REPO=DIR node test/domain/lending/upstream/compare.mjs
//
// Reads Git objects at the locked commit, never a working tree, checks every
// digest first and writes nothing to the website. Each divergence must equal
// what a named rule predicts, exactly. Anything else is `unexplained` and the
// run exits 1. Exit 2 means the comparison did not run; that is not a pass.
import { spawnSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { listTree, readBlobs, resolveCommit } from "../../../../src/git/objects.mjs";
import { sha256, digest } from "../../../../src/lib/canonical.mjs";
import { prng } from "../../../../src/domain/replay/lib/prng.mjs";
import { fixedAccount, validateSnapshot, reconstruct } from "../../../../src/domain/lending/position.mjs";
import { profile } from "../../../../src/domain/lending/profiles.mjs";
import { WAD, RAY } from "../../../../src/domain/lending/fixed.mjs";
import { createReplay } from "../../../../src/domain/chains/replay.mjs";
import { NETWORKS } from "../../../../src/domain/chains/profiles.mjs";
import { createLedger } from "../../../../src/domain/replay/ledger.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const AS_OF = "2026-01-01T00:00:00Z", OBS = "2025-12-31T23:59:00Z";

export function materialize(repo, lock, dir) {
  const commit = resolveCommit(repo, lock.commit), tree = new Map(listTree(repo, commit).map((e) => [e.path, e.oid]));
  const wanted = Object.entries(lock.files), missing = wanted.filter(([p]) => !tree.has(p)).map(([p]) => p);
  if (missing.length) throw new Error(`drift: missing ${missing.join(", ")}`);
  const blobs = readBlobs(repo, wanted.map(([p]) => tree.get(p)));
  for (const [p, want] of wanted) {
    const body = blobs.get(tree.get(p));
    if (sha256(body) !== want) throw new Error(`drift: ${p}`);
    mkdirSync(join(dir, dirname(p)), { recursive: true }); writeFileSync(join(dir, p), body);
  }
}

function runUpstream(dir, jobs) {
  const child = join(here, "child.mjs"), guard = join(here, "../../../support/no-network.mjs");
  const r = spawnSync(process.execPath, ["--permission", `--allow-fs-read=${dir}`, `--allow-fs-read=${child}`, `--allow-fs-read=${guard}`, "--no-warnings", "--import", guard, child, dir], { input: JSON.stringify(jobs), encoding: "utf8", maxBuffer: 1 << 29, env: {}, timeout: 120_000 });
  if (r.status !== 0) throw new Error(`upstream process failed: ${r.stderr.slice(0, 600)}`);
  return JSON.parse(r.stdout);
}

// ---- lending ---------------------------------------------------------------
const price = (v) => ({ status: "observed", value: String(v), observed_at: OBS, known_at: OBS, source_id: "synthetic:oracle" });
function boundarySnapshot(r) { // debts placed near adjusted collateral, where rounding matters
  const legs = [], n = r.int(1, 3); let adjusted = 0n;
  const digits = r.int(1, 14);
  for (let i = 0; i < n; i++) {
    const units = r.big(1n, 10n ** BigInt(digits)), lt = r.pick([0, 7825, 8001, r.int(1, 9999)]);
    legs.push({ leg_id: `c${i}`, side: "collateral", decimals: 8, scaled_balance: units.toString(), index_ray: r.pick([RAY, r.big(RAY, 2n * RAY)]).toString(), price: price(100_000_000), liquidation_threshold_bps: lt, ltv_bps: 0, enabled_as_collateral: true });
    adjusted += (units * BigInt(legs.at(-1).index_ray) * BigInt(lt)) / (RAY * 10_000n);
  }
  const near = adjusted + BigInt(r.int(-2, 2));
  legs.push({ leg_id: "d", side: "debt", decimals: 8, scaled_balance: (near > 0n ? near : 1n).toString(), index_ray: RAY.toString(), price: price(100_000_000) });
  return { schema: "dsi-lending-snapshot/1", as_of: AS_OF, base_currency: { symbol: "SYNTH", decimals: 8 }, max_price_age_seconds: 3600, accounts: [{ account_id: "a", legs }] };
}
function toManifest(s) {
  const m = { schema: "aave-replay-manifest/1", chain_id: 1, market: "synthetic", implementation: { id: "synthetic", code_hash: "x", valid_from_block: 0, valid_to_block: 9 }, reserves: {}, oracle_rounds: {}, governance: [], events: [], reads: [],
    headers: { 1: "h1", 2: "h2" }, cutoff: { block: 2, hash: "h2" }, ranges: [[2, 2]], start_state: { block: 1, hash: "h1", available: true, indices: {}, accounts: {} } };
  for (const a of s.accounts) for (const l of a.legs) {
    const k = `${a.account_id}/${l.leg_id}`;
    m.reserves[k] = { asset_mode: "standard", decimals: l.decimals, lt_bps: l.liquidation_threshold_bps ?? 0, metadata_observation: "synthetic" };
    m.start_state.indices[k] = { liquidity_index: l.index_ray, variable_borrow_index: l.index_ray };
    if (l.price?.status === "observed" && l.price.value) m.oracle_rounds[k] = { price: l.price.value, block: l.price.known_at > s.as_of ? 3 : 1 };
    (m.start_state.accounts[a.account_id] ??= {})[k] = l.side === "debt" ? { scaled_debt: l.scaled_balance } : { scaled_supply: l.scaled_balance, collateral: l.enabled_as_collateral };
  }
  return m;
}
const V33 = profile("aave-v3.3"), ADAPTER_RULES = { ...V33, zero_threshold_collateral_counts: true };
const verdict = (hf) => (hf === null ? "no_debt" : BigInt(hf) < WAD ? "eligible" : "not_eligible");

function judgeLending(s, got, tally) {
  const parsed = new Map(validateSnapshot(s).map((a) => [a.id, a.legs.filter((l) => l.scaled !== 0n && (l.side === "debt" || l.enabled))]));
  const old = reconstruct(s, "aave-v3.3"), now = reconstruct(s, "aave-v3.7");
  old.accounts.forEach((a, i) => {
    const up = got?.[a.account_id], legs = parsed.get(a.account_id);
    if (!up) { tally(legs.length ? "unexplained" : "same"); return; }
    if (a.unpriced.length) { tally(up.withheld ? "same" : a.unpriced.every((u) => u.reason === "stale") ? "price_age_not_in_manifest" : "unexplained"); return; }
    const p = fixedAccount(legs, ADAPTER_RULES), hf = p.hf === null ? null : p.hf.toString();
    if (up.withheld || up.collateral_base !== p.collateral.toString() || up.debt_base !== p.debt.toString() || up.health_factor_wad !== hf || up.avg_lt_bps !== Number(p.avgLt)) return tally("unexplained");
    const labels = [];
    if (hf !== a.fixed.health_factor_wad) labels.push("zero_threshold_collateral_averaged_in");
    if (a.fixed_state === "debt_rounds_to_zero") labels.push("dust_debt_reported_as_no_debt");
    if (hf !== now.accounts[i].fixed.health_factor_wad) labels.push("differs_from_v3.7_value");
    if (verdict(hf) !== verdict(now.accounts[i].fixed.health_factor_wad)) labels.push("differs_from_v3.7_verdict");
    if (verdict(hf) !== verdict(a.fixed.health_factor_wad)) labels.push("differs_from_v3.3_verdict");
    labels.length ? labels.forEach(tally) : tally("same");
  });
}
const units8 = (v) => { const t = BigInt(v).toString().padStart(9, "0"); return `${t.slice(0, -8)}.${t.slice(-8)}`; };
const plainIndex = (s) => { const c = structuredClone(s); for (const l of c.accounts[0].legs) l.index_ray = RAY.toString(); return c; };
const toLegs = (s) => s.accounts[0].legs.map((l) => ({ id: l.leg_id, side: l.side, amount: units8(l.scaled_balance), price: "1", price_status: "observed", ...(l.side === "collateral" ? { lt_bps: l.liquidation_threshold_bps, collateral_enabled: true } : {}) }));
function judgePosition(s, got, tally) {
  const [legs] = validateSnapshot(s).map((a) => a.legs), p = fixedAccount(legs, ADAPTER_RULES), exact = reconstruct(s, "aave-v3.7").accounts[0];
  if (got?.outcome !== "computed" || got.health_factor.protocol_wad !== p.hf.toString() || got.health_factor.exact.replace(/\/1$/, "") !== exact.exact.health_factor) return tally("unexplained");
  tally(verdict(got.health_factor.protocol_wad) === verdict(exact.fixed.health_factor_wad) ? "same_verdict_as_v3.7" : "differs_from_v3.7_verdict");
}

// ---- fork classification ---------------------------------------------------
function forkCase(r) {
  const start = 100, tip = start + r.int(2, 9), held = r.int(start, tip - 1), depth = r.int(0, tip - start), split = tip - depth;
  const ours = [], theirs = [];
  for (let n = start; n <= tip; n++) ours.push({ number: n, hash: `a${n}`, parentHash: n === start ? "genesis" : `a${n - 1}` });
  const end = split + r.int(depth ? 1 : 0, depth + 2);
  for (let n = start; n <= end; n++) theirs.push(n <= split ? ours[n - start] : { number: n, hash: `b${n}`, parentHash: n - 1 <= split ? `a${n - 1}` : `b${n - 1}` });
  return { input: { stored: ours.filter((h) => h.number >= held), incoming: theirs.at(-1), source: theirs, finalized: r.int(held, tip) }, ours, theirs, split, tip };
}
function judgeFork(c, got, tally) {
  const { stored, incoming, finalized } = c.input, net = "eip155:1", first = stored[0];
  const e = createReplay({ network: net, start: { position: first.number, hash: first.hash }, maxRewind: 100 });
  const send = (h) => e.apply({ op: "header", network: net, position: h.number, hash: h.hash, parent: h.parentHash });
  stored.slice(1).forEach(send); e.apply({ op: "head", network: net, hash: stored.at(-1).hash });
  if (finalized > first.number) { const f = stored.find((h) => h.number === finalized); e.apply({ op: "finalized", network: net, position: f.number, hash: f.hash }); }
  c.theirs.filter((h) => h.number > first.number).forEach(send); e.apply({ op: "head", network: net, hash: incoming.hash });
  const st = e.status(), mine = st.state === "halted" ? st.reason : c.split < first.number ? "unknown_ancestor" : c.split < c.tip ? "shallow_reorg" : "none";
  // The scan starts below the incoming height, so held blocks at or above that height are never compared.
  const top = Math.min(c.tip, incoming.number - 1), rule = c.split < first.number ? "unknown_ancestor" : top <= c.split ? "none" : c.split + 1 <= finalized ? "finalized_conflict" : "shallow_reorg";
  if (got.kind !== rule) return tally("unexplained");
  tally(got.kind === mine ? "same" : `${mine === "shallow_reorg" ? "reorg" : mine}_reported_as_${got.kind}`);
}

// ---- ingestion -------------------------------------------------------------
const envelope = (subject, value) => ({ evidence_type: "market_feed", sub_kind: "spot_price", source_id: "synthetic", subject_id: subject, dataset: "price", licence_id: "synthetic", raw_ref: null, status: "observed", observed_at: OBS, unit: "usd", value, venue: "synthetic", locator: "GET synthetic.invalid/x" });
const T = (i) => new Date(Date.UTC(2026, 0, 1, 0, 0, i)).toISOString().replace(".000", "");
function ingestCase(r) { // one subject with restatements, delivered at least once and possibly out of order
  const revs = r.int(1, 3), order = r.shuffle([...Array(revs).keys(), ...Array.from({ length: r.int(0, 2) }, () => r.int(0, revs - 1))]);
  return { revs, order, input: { deliveries: order.map((v, i) => ({ ctx: { run_id: "r", ingested_at: T(i) }, page: { source_id: "synthetic", partition: "p", cursor: "1", as_of: OBS }, items: [{ envelope: envelope("x", String(100 + v)) }] })) } };
}
function judgeIngest(c, got, tally) {
  const l = createLedger({ maxAgeSeconds: 3600, allowedLicences: ["ok"] });
  c.order.forEach((v, i) => l.deliver({ attempt_id: `a${i}`, known_at: T(i), items: [{ source_id: "s", partition: "p", subject_id: "x", event_id: "e", observed_at: OBS, source_revision: v + 1, status: "observed", value: String(100 + v), raw_digest: digest(v), licence: "ok" }] }));
  const mine = l.read({ source_id: "s", partition: "p", subject_id: "x", asOf: T(59) }).value, theirs = got.rows.find((x) => x.state === "current")?.value;
  if (theirs !== String(100 + [...new Set(c.order)].at(-1))) return tally("unexplained"); // rule: a repeated page is dropped, and the last new content is current
  if (theirs === mine) return tally("same_current_value");
  tally("late_restatement_becomes_current"); // the website contract has no source revision to order by
}

function judgeAdmission(record, tally) {
  const slug = { "eip155:1": "ethereum", "bip122:000000000019d6689c085ae165831e93": "bitcoin", "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp": "solana", "eip155:42161": "arbitrum-one", "eip155:10": "op-mainnet", "eip155:8453": "base", "eip155:137": "polygon-pos", "eip155:43114": "avalanche-c-chain", "eip155:56": "bnb-smart-chain" };
  for (const [id, n] of Object.entries(NETWORKS)) {
    const u = record.production.find((x) => x.slug === slug[id]), a = n.product_admission;
    tally(u && u.decision === a.decision && u.effective_source === a.effective_source && u.reason === a.reason && record.revision === a.revision && n.dsi_admission === "research_only" ? "same" : "unexplained");
  }
}

export function compare(repo, { seed = 20261224, runs = 2000 } = {}) {
  const lock = JSON.parse(readFileSync(join(here, "upstream-lock.json"))), dir = mkdtempSync(join(tmpdir(), "dsi-upstream-"));
  try {
    materialize(repo, lock, dir);
    const golden = JSON.parse(readFileSync(join(here, "..", "golden.v1.json"))).cases.map((c) => c.snapshot);
    const gen = (k, f) => Array.from({ length: runs }, (_, i) => f(prng(seed + k * 1_000_000 + i)));
    const snaps = [...golden, ...gen(0, boundarySnapshot)], plain = gen(1, boundarySnapshot).map(plainIndex), forks = gen(2, forkCase), feeds = gen(3, ingestCase);
    const jobs = [...snaps.map((s) => ({ kind: "aave", input: toManifest(s) })), ...plain.map((s) => ({ kind: "position", input: { legs: toLegs(s) } })), ...forks.map((c) => ({ kind: "fork", input: c.input })), ...feeds.map((c) => ({ kind: "ingest", input: c.input }))];
    const out = runUpstream(dir, jobs), report = {}, first = {};
    let at = 0;
    const each = (area, cases, judge) => { for (const c of cases) { const o = out[at++]; const tally = (k) => { ((report[area] ??= { cases: cases.length }))[k] = (report[area][k] ?? 0) + 1; if (k === "unexplained" || !k.startsWith("same")) first[`${area}/${k}`] ??= { input_digest: digest(c.input ?? c), index: cases.indexOf(c) }; }; if (o.error) tally("unexplained"); else judge(c, o.ok, tally); } };
    each("aave_replay", snaps, judgeLending); each("position_math", plain, judgePosition); each("fork_recovery", forks, judgeFork); each("ingest_contract", feeds, judgeIngest);
    report.network_admission = { cases: 9 }; judgeAdmission(JSON.parse(readFileSync(join(dir, "docs/decisions/cloudflare-network-admission.json"))), (k) => { report.network_admission[k] = (report.network_admission[k] ?? 0) + 1; });
    const unexplained = Object.values(report).reduce((a, r) => a + (r.unexplained ?? 0), 0);
    return { schema: "dsi-upstream-comparison/1", commit: lock.commit, lock_digest: digest(lock), seed, runs, input_digest: digest(jobs), unexplained, report, first_example: first };
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const repo = process.env.DSI_WEBSITE_REPO;
  if (!repo) { console.error("not run: set DSI_WEBSITE_REPO to a clone of the website"); process.exit(2); }
  try { const r = compare(repo); console.log(JSON.stringify(r, null, 2)); process.exitCode = r.unexplained ? 1 : 0; } catch (e) { console.error(`not run: ${e.message}`); process.exit(2); }
}
