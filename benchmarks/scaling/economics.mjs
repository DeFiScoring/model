// Yearly cost, break-even use and the buy, defer or optimize decision (#32). All money is in US dollars.
import { fail } from "../../src/lib/errors.mjs";

const num = (x) => (typeof x === "number" && Number.isFinite(x) && x >= 0 ? x : null);
const HOURS = 8760;

/**
 * x: { price, residual_share, years, active_watts, idle_watts, active_hours, kwh_price, storage_gb, storage_growth_gb, storage_gb_price,
 *      egress_gb, egress_gb_price, hourly, review_hours, review_hourly }
 * An owned machine is idle for the rest of the year and that power is counted. A missing input makes the total unknown.
 */
export function yearlyCost(x, kind) {
  if (!["owned", "hourly"].includes(kind)) fail("usage", "unknown_kind");
  const missing = [];
  const need = (k) => { const v = num(x[k]); if (v === null) missing.push(k); return v ?? 0; };
  const parts = kind === "owned" ? {
    depreciation: (need("price") * (1 - need("residual_share"))) / Math.max(need("years"), 1e-9),
    energy: ((need("active_hours") * need("active_watts") + (HOURS - need("active_hours")) * need("idle_watts")) / 1000) * need("kwh_price"),
    rental: 0,
  } : { depreciation: 0, energy: 0, rental: need("active_hours") * need("hourly") };
  parts.storage = (need("storage_gb") + need("storage_growth_gb") / 2) * need("storage_gb_price") * 12;
  parts.egress = need("egress_gb") * need("egress_gb_price");
  parts.review = need("review_hours") * need("review_hourly");
  const uniq = [...new Set(missing)].sort();
  return { parts, total: uniq.length ? null : Object.values(parts).reduce((a, b) => a + b, 0), missing: uniq };
}
export const perAccepted = (cost, accepted) => (cost.total === null || !(accepted > 0) ? null : cost.total / accepted);

/**
 * Hours a year at which owning costs the same as renting by the hour. speed_ratio is how many times faster
 * the rented machine finishes the same accepted work. Null means that owning never breaks even within a year.
 */
export function breakEvenHours({ price, residual_share, years, active_watts, idle_watts, kwh_price, hourly, speed_ratio }) {
  if ([price, residual_share, years, active_watts, idle_watts, kwh_price, hourly, speed_ratio].some((v) => num(v) === null) || years === 0 || speed_ratio === 0) return { hours: null, status: "unknown" };
  const fixed = (price * (1 - residual_share)) / years + ((HOURS * idle_watts) / 1000) * kwh_price;
  const saved = hourly / speed_ratio - ((active_watts - idle_watts) / 1000) * kwh_price;
  const hours = saved > 0 ? fixed / saved : Infinity;
  return hours <= HOURS ? { hours, status: "known" } : { hours: null, status: "never_within_a_year" };
}

/** Recomputes f with each input at its low and high end, one at a time. */
export function sensitivity(f, base, ranges) {
  const rows = Object.entries(ranges).map(([input, [low, high]]) => ({ input, low, high, at_low: f({ ...base, [input]: low }), at_high: f({ ...base, [input]: high }) }));
  return { base: f(base), rows };
}

/**
 * evidence: { quality_parity, bottleneck, current_cost, proposed_cost, service_benefit, software_fixes_tried, all_measured }
 * A faster token rate is not an input, because speed alone cannot justify scaling.
 */
export function decide(evidence) {
  const missing = [];
  if (evidence.all_measured !== true) missing.push("measured_workload");
  if (evidence.quality_parity !== true) missing.push("quality_parity");
  if (!evidence.bottleneck) missing.push("workload_bottleneck");
  const cheaper = num(evidence.current_cost) !== null && num(evidence.proposed_cost) !== null && evidence.proposed_cost < evidence.current_cost;
  if (!cheaper && !evidence.service_benefit) missing.push("lower_cost_or_service_benefit");
  if (missing.length) return { action: "defer", missing };
  if (evidence.software_fixes_tried !== true) return { action: "optimize", missing: ["software_fixes_tried"] };
  return { action: "buy", missing: [], needs: "human_approval" };
}
