// Independent reconstruction of lending accounts from an immutable snapshot.
//
// Each account is computed twice: exactly over rationals, and in the scaled
// integers a named release would produce. The two answer different questions.
// The exact value is the economics. The integer value is the verdict the
// contract would give. Neither is a product grade.
//
// Rules that hold everywhere:
//   * an account is one netting set; accounts are never pooled;
//   * a missing, stale, future or non-positive price is never a zero. The
//     account becomes undetermined, with a bound when one side is still known;
//   * zero debt, an undefined ratio and a debt that rounds to zero are three
//     different states;
//   * liquidation_eligible describes a threshold crossing. It does not say a
//     liquidation happened.
import * as R from "../replay/lib/rational.mjs";
import { instant } from "../replay/lib/evidence.mjs";
import { digest } from "../replay/lib/canonical.mjs";
import { WAD, RAY, BPS, mulDiv, u256 } from "./fixed.mjs";
import { profile as getProfile } from "./profiles.mjs";

export class SnapshotError extends TypeError {
  constructor(code, where) { super(where ? `${code}:${where}` : code); this.code = code; this.where = where ?? null; }
}
const UINT = /^(0|[1-9]\d*)$/;
const uint = (v, where) => { if (typeof v !== "string" || !UINT.test(v)) throw new SnapshotError("expected_uint_string", where); return u256(BigInt(v)); };
const bps = (v, where) => { if (!Number.isInteger(v) || v < 0 || v > 10_000) throw new SnapshotError("expected_bps", where); return BigInt(v); };

/** Why this price cannot be used at as_of, or null when it can. */
export function priceProblem(price, asOf, maxAgeSeconds) {
  if (!price || typeof price !== "object") return "missing";
  if (price.status !== "observed") return price.status === "withheld" ? "withheld" : price.reason || price.status || "missing";
  if (typeof price.value !== "string" || !UINT.test(price.value)) return "malformed";
  if (BigInt(price.value) === 0n) return "non_positive";
  let observed, known;
  try { observed = instant(price.observed_at); known = instant(price.known_at); } catch { return "malformed"; }
  const now = instant(asOf, "as_of");
  if (known > now) return "not_yet_known";
  if (observed > known) return "observed_after_known";
  if (now - observed > maxAgeSeconds * 1000) return "stale";
  return null;
}

function parseLeg(leg, where) {
  if (!["collateral", "debt"].includes(leg.side)) throw new SnapshotError("bad_side", where);
  if (!Number.isInteger(leg.decimals) || leg.decimals < 0 || leg.decimals > 36) throw new SnapshotError("bad_decimals", where);
  const index = uint(leg.index_ray, `${where}.index_ray`);
  if (index < RAY) throw new SnapshotError("index_below_one", where);
  const out = { id: leg.leg_id, side: leg.side, scaled: uint(leg.scaled_balance, `${where}.scaled_balance`), index, unit: 10n ** BigInt(leg.decimals), price: leg.price };
  if (leg.side === "collateral") {
    if (typeof leg.enabled_as_collateral !== "boolean") throw new SnapshotError("bad_collateral_flag", where);
    out.enabled = leg.enabled_as_collateral;
    out.lt = bps(leg.liquidation_threshold_bps, `${where}.liquidation_threshold_bps`);
    out.ltv = bps(leg.ltv_bps, `${where}.ltv_bps`);
    if (out.ltv > out.lt) throw new SnapshotError("ltv_above_threshold", where);
  }
  return out;
}

export function validateSnapshot(s) {
  if (!s || s.schema !== "dsi-lending-snapshot/1") throw new SnapshotError("unsupported_schema");
  instant(s.as_of, "as_of");
  if (!Number.isInteger(s.max_price_age_seconds) || s.max_price_age_seconds < 0) throw new SnapshotError("bad_max_price_age");
  if (!Number.isInteger(s.base_currency?.decimals) || s.base_currency.decimals < 0 || s.base_currency.decimals > 36) throw new SnapshotError("bad_base_currency");
  const seen = new Set();
  return s.accounts.map((a) => {
    if (typeof a.account_id !== "string" || !a.account_id) throw new SnapshotError("bad_account_id");
    if (seen.has(a.account_id)) throw new SnapshotError("duplicate_account", a.account_id);
    seen.add(a.account_id);
    const ids = new Set();
    return { id: a.account_id, legs: a.legs.map((l) => {
      const where = `${a.account_id}/${l.leg_id}`;
      if (typeof l.leg_id !== "string" || !l.leg_id || ids.has(l.leg_id)) throw new SnapshotError("duplicate_or_missing_leg", where);
      ids.add(l.leg_id);
      return parseLeg(l, where);
    }) };
  });
}

// ---- exact side ------------------------------------------------------------
const exactValue = (leg, baseUnit) => // tokens x price, in whole base currency
  R.rat(leg.scaled * leg.index * BigInt(leg.price.value), RAY * leg.unit * baseUnit);

function exactAccount(priced, baseUnit) {
  let collateral = R.ZERO, adjusted = R.ZERO, borrowPower = R.ZERO, debt = R.ZERO;
  for (const l of priced) {
    const v = exactValue(l, baseUnit);
    if (l.side === "debt") debt = R.add(debt, v);
    else {
      collateral = R.add(collateral, v);
      adjusted = R.add(adjusted, R.mul(v, R.rat(l.lt, BPS)));
      borrowPower = R.add(borrowPower, R.mul(v, R.rat(l.ltv, BPS)));
    }
  }
  return { collateral, adjusted, borrowPower, debt };
}

// ---- integer side ----------------------------------------------------------
export function fixedAccount(legs, p) {
  let collateral = 0n, debt = 0n, sumLt = 0n, sumLtv = 0n;
  for (const l of legs) {
    const price = BigInt(l.price.value);
    if (l.side === "debt") {
      const units = mulDiv(l.scaled, l.index, RAY, p.debt_index);
      debt = u256(debt + mulDiv(units, price, l.unit, p.debt_value));
    } else {
      if (l.lt === 0n && !p.zero_threshold_collateral_counts) continue;
      const units = mulDiv(l.scaled, l.index, RAY, p.collateral_index);
      const value = mulDiv(units, price, l.unit, "floor");
      collateral = u256(collateral + value);
      sumLt = u256(sumLt + u256(value * l.lt));
      sumLtv = u256(sumLtv + u256(value * l.ltv));
    }
  }
  const avgLt = collateral === 0n ? 0n : sumLt / collateral;
  const avgLtv = collateral === 0n ? 0n : sumLtv / collateral;
  let hf = null;
  if (debt !== 0n) {
    hf = p.hf === "untruncated_threshold"
      ? mulDiv(sumLt, WAD, debt, "half_up") / BPS
      : mulDiv(mulDiv(collateral, avgLt, BPS, "half_up"), WAD, debt, "half_up");
  }
  const power = mulDiv(collateral, avgLtv, BPS, p.borrow_power);
  return { collateral, debt, avgLt, avgLtv, hf, available: power > debt ? power - debt : 0n };
}

// ---- account and portfolio -------------------------------------------------
function reconstructAccount(acct, ctx) {
  const active = acct.legs.filter((l) => l.scaled !== 0n && (l.side === "debt" || l.enabled));
  const unpriced = [], priced = [];
  for (const l of active) {
    const why = priceProblem(l.price, ctx.asOf, ctx.maxAge);
    if (why) unpriced.push({ leg_id: l.id, side: l.side, reason: why }); else priced.push(l);
  }
  const x = exactAccount(priced, ctx.baseUnit);
  const base = { account_id: acct.id, unpriced };

  if (unpriced.length) {
    const sides = new Set(unpriced.map((u) => u.side));
    // More collateral can only raise the ratio, more debt can only lower it.
    const known = x.debt.n > 0n ? R.div(x.adjusted, x.debt) : null;
    const lower = !sides.has("debt") ? known : null;
    const upper = !sides.has("collateral") ? known : null;
    // Unknown positive debt with no enabled collateral has a ratio of zero.
    const noCollateral = !active.some((l) => l.side === "collateral") && sides.has("debt");
    const up = noCollateral ? R.ZERO : upper;
    // The verdict is the release's integer verdict, so a bound decides it only
    // beyond the most that rounding could move it: one token unit and one base
    // unit per priced leg, one basis point of a truncated average, and the
    // last place of the ratio.
    const unit = R.rat(ctx.baseUnit), adj = R.mul(x.adjusted, unit), debt = R.mul(x.debt, unit);
    const slack = R.sum([R.rat(4n), R.div(debt, R.rat(WAD)), ...priced.map((l) => R.add(R.ONE, R.rat(BigInt(l.price.value), l.unit))), ...(ctx.profile.hf === "truncated_threshold" ? [R.mul(x.collateral, R.div(unit, R.rat(BPS)))] : [])]);
    let eligible = null;
    if (!active.some((l) => l.side === "debt")) eligible = false;
    else if (noCollateral && ctx.profile.debt_value === "ceil") eligible = true; // any debt rounds up to at least one unit
    else if (!sides.has("collateral") && debt.n > 0n && R.lt(R.add(adj, slack), debt)) eligible = true;
    else if (!sides.has("debt") && R.lt(R.add(debt, slack), adj)) eligible = false;
    return { ...base, health_state: "undetermined", debt_ratio_state: "undetermined",
      exact: { collateral_value: null, adjusted_collateral: null, debt_value: null, health_factor: null, ltv: null, weighted_threshold: null, buffer: null, uniform_price_drop_to_threshold: null },
      bounds: { lower: lower && R.toString(lower), upper: up && R.toString(up) },
      fixed: null, fixed_state: "undetermined", liquidation_eligible: eligible, eligibility_basis: eligible === null ? "undetermined" : "bound" };
  }

  const f = fixedAccount(priced, ctx.profile);
  const hasDebt = x.debt.n > 0n, hasColl = x.collateral.n > 0n;
  const hf = hasDebt ? R.div(x.adjusted, x.debt) : null;
  return { ...base,
    health_state: hasDebt ? "defined" : "no_debt",
    debt_ratio_state: hasDebt ? (hasColl ? "defined" : "undefined_no_collateral") : (hasColl ? "zero_debt" : "empty"),
    exact: {
      collateral_value: R.toString(x.collateral), adjusted_collateral: R.toString(x.adjusted), debt_value: R.toString(x.debt),
      health_factor: hf && R.toString(hf),
      ltv: hasColl ? R.toString(R.div(x.debt, x.collateral)) : null,
      weighted_threshold: hasColl ? R.toString(R.div(x.adjusted, x.collateral)) : null,
      buffer: R.toString(R.sub(x.adjusted, x.debt)),
      // Same proportional fall in every collateral price that brings HF to one.
      uniform_price_drop_to_threshold: hasDebt && x.adjusted.n > 0n && !R.lt(hf, R.ONE) ? R.toString(R.sub(R.ONE, R.div(x.debt, x.adjusted))) : null,
    },
    bounds: null,
    fixed: {
      total_collateral_base: f.collateral.toString(), total_debt_base: f.debt.toString(),
      avg_liquidation_threshold_bps: f.avgLt.toString(), avg_ltv_bps: f.avgLtv.toString(),
      health_factor_wad: f.hf === null ? null : f.hf.toString(), available_borrows_base: f.available.toString(),
    },
    fixed_state: f.debt !== 0n ? "defined" : hasDebt ? "debt_rounds_to_zero" : "no_debt",
    liquidation_eligible: f.hf !== null && f.hf < WAD, eligibility_basis: "fixed" };
}

export function reconstruct(snapshot, profileId) {
  const p = getProfile(profileId);
  const accounts = validateSnapshot(snapshot);
  const ctx = { asOf: snapshot.as_of, maxAge: snapshot.max_price_age_seconds, baseUnit: 10n ** BigInt(snapshot.base_currency.decimals), profile: p };
  const results = accounts.map((a) => reconstructAccount(a, ctx)).sort((a, b) => (a.account_id < b.account_id ? -1 : 1));
  const breached = results.filter((r) => r.liquidation_eligible === true).map((r) => r.account_id);
  const undetermined = results.filter((r) => r.liquidation_eligible === null).map((r) => r.account_id);
  const hfs = results.map((r) => r.exact.health_factor).filter((h) => h !== null).map(R.parse);
  return {
    schema: "dsi-lending-reconstruction/1", evidence_class: "deterministic_calculation", profile: p.id, as_of: snapshot.as_of,
    input_digest: digest(snapshot), accounts: results,
    portfolio: {
      state: breached.length ? "breach" : undetermined.length ? "undetermined" : "no_breach",
      breached_accounts: breached, undetermined_accounts: undetermined,
      // Any undetermined account could be worse, so the minimum is then unknown.
      worst_health_factor: hfs.length && !results.some((r) => r.health_state === "undetermined") ? R.toString(hfs.reduce(R.min)) : null,
      worst_known_health_factor: hfs.length ? R.toString(hfs.reduce(R.min)) : null,
      pooled_health_factor: null, // Deliberately absent: accounts are separate netting sets.
    },
    limits: ["research calculation, not a score, grade or credit decision", "efficiency-mode parameters must be resolved into each leg before reconstruction"],
  };
}
