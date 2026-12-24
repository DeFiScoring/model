// Exploratory methods, usable only against a declared hypothesis. The
// declaration must predate the data it is tested on, and must fix the test,
// its level and what was already looked at. Results are estimates or modelled
// probabilities. None of them is an observation.
import { instant } from "../replay/lib/evidence.mjs";
import { digest, deepFreeze } from "../replay/lib/canonical.mjs";
import { prng } from "../replay/lib/prng.mjs";
import { sig, mean, normalCdf, gammaQuantile } from "./estimators.mjs";

export const TESTS = Object.freeze(["level_change", "anomaly", "event_rate", "simulated_breach"]);
export function declare(h) {
  if (!TESTS.includes(h?.test)) throw new TypeError("unknown_test");
  for (const k of ["id", "statement", "would_refute"]) if (typeof h[k] !== "string" || !h[k]) throw new TypeError(`declaration_missing_${k}`);
  if (!(h.alpha > 0 && h.alpha <= 0.1)) throw new RangeError("alpha_between_0_and_0.1");
  if (!Number.isSafeInteger(h.comparisons) || h.comparisons < 1) throw new TypeError("comparisons_required");
  instant(h.declared_at, "declared_at");
  return deepFreeze({ ...structuredClone(h), digest: digest(h) });
}
function gate(h, test, dataFrom) {
  if (!h?.digest || h.test !== test) throw new TypeError("declared_hypothesis_required");
  const { digest: d, ...body } = h; if (digest(body) !== d) throw new TypeError("declaration_altered");
  if (instant(h.declared_at) > instant(dataFrom, "data_from")) return { ok: false, out: deepFreeze({ state: "abstained", reason: "declared_after_data_began", hypothesis: h.id }) };
  return { ok: true, level: h.alpha / h.comparisons }; // Bonferroni over everything declared
}

/**
 * Is there one change in level? The largest standardized CUSUM is compared
 * with block permutations of the same data, so serial dependence up to the
 * block length is kept.
 */
export function levelChange(xs, { hypothesis, dataFrom, seed, block, permutations = 999, minEach }) {
  const g = gate(hypothesis, "level_change", dataFrom); if (!g.ok) return g.out;
  if (!Number.isSafeInteger(block) || block < 1 || !Number.isSafeInteger(permutations) || !Number.isSafeInteger(seed)) throw new TypeError("block_seed_and_permutations_required");
  if (!Number.isSafeInteger(minEach) || minEach < 2) throw new TypeError("min_each_required");
  if (xs.length < 2 * minEach || Math.floor(xs.length / block) < 8) return deepFreeze({ state: "abstained", reason: "too_few_observations" });
  if ((1 / (permutations + 1)) > g.level) throw new RangeError("too_few_permutations_for_level");
  if (xs.every((x) => x === xs[0])) return deepFreeze({ state: "abstained", reason: "constant_series" });
  const scan = (v) => { const m = mean(v), n = v.length; let s = 0, best = 0, at = null; for (let i = 0; i < n - 1; i++) { s += v[i] - m; const k = i + 1; if (k < minEach || n - k < minEach) continue; const stat = Math.abs(s) / Math.sqrt((k * (n - k)) / n); if (stat > best) { best = stat; at = k; } } return { best, at }; };
  const seen = scan(xs), r = prng(seed), blocks = []; for (let i = 0; i < xs.length; i += block) blocks.push(xs.slice(i, i + block));
  let over = 1; for (let i = 0; i < permutations; i++) if (scan(r.shuffle(blocks).flat()).best >= seen.best - 1e-12) over++;
  const p = over / (permutations + 1);
  return deepFreeze({ state: "estimated", evidence_class: "statistical_estimate", hypothesis: hypothesis.id, seed, p_value: sig(p), level: sig(g.level), rejects_no_change: p <= g.level, candidate_index: seen.at, shift: sig(mean(xs.slice(seen.at)) - mean(xs.slice(0, seen.at))) });
}

/** Robust distance of new points from a reference window (median and MAD). Short windows misjudge spread, so 100 points are the floor. */
export function anomalies(reference, points, { hypothesis, dataFrom, minReference }) {
  const g = gate(hypothesis, "anomaly", dataFrom); if (!g.ok) return g.out;
  if (!Number.isSafeInteger(minReference) || minReference < 100) throw new RangeError("min_reference_of_100_required");
  if (reference.length < minReference) return deepFreeze({ state: "abstained", reason: "reference_too_short" });
  const med = (v) => { const s = [...v].sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
  const m = med(reference), mad = med(reference.map((x) => Math.abs(x - m))); if (mad === 0) return deepFreeze({ state: "abstained", reason: "no_spread_in_reference" });
  const level = g.level / points.length;
  return deepFreeze({ state: "estimated", evidence_class: "statistical_estimate", hypothesis: hypothesis.id, level: sig(level), assumes: "normal, independent reference values; the level is approximate because the spread is estimated", points: points.map((x, i) => { const z = (x - m) / (mad * 1.482602218505602), p = 2 * normalCdf(-Math.abs(z)); return { index: i, robust_z: sig(z), p_value: sig(p), flagged: p <= level }; }), meaning: "Unusual against the window. The cause is not known." });
}

/**
 * Gamma-Poisson event rate under several declared priors. It abstains when
 * priors disagree, and when the data carry less weight than declared: similar
 * priors agreeing with each other is not evidence.
 */
export function eventRate({ events, exposure, priors, maxSpread, minDataWeight }, { hypothesis, dataFrom }) {
  const g = gate(hypothesis, "event_rate", dataFrom); if (!g.ok) return g.out;
  if (!Number.isSafeInteger(events) || events < 0 || !(exposure > 0) || !(maxSpread > 1) || !(minDataWeight > 0 && minDataWeight < 1)) throw new RangeError("events_exposure_spread_and_data_weight_required");
  if (!Array.isArray(priors) || priors.length < 2 || priors.some((p) => !(p.shape > 0 && p.rate > 0 && typeof p.basis === "string" && p.basis))) throw new TypeError("two_or_more_priors_with_a_basis_required");
  const by_prior = priors.map((p) => ({ basis: p.basis, prior_mean: sig(p.shape / p.rate), posterior_mean: sig((p.shape + events) / (p.rate + exposure)), weight_of_data: sig(exposure / (p.rate + exposure)), interval_95: [0.025, 0.975].map((q) => sig(gammaQuantile(q, p.shape + events) / (p.rate + exposure))) })), m = by_prior.map((x) => x.posterior_mean), spread = Math.max(...m) / Math.min(...m), reason = by_prior.some((x) => x.weight_of_data < minDataWeight) ? "too_little_data" : spread > maxSpread ? "prior_dominates" : null;
  return deepFreeze({ state: reason ? "abstained" : "estimated", ...(reason ? { reason } : {}), evidence_class: "statistical_estimate", hypothesis: hypothesis.id, unit: "events per unit of exposure", events, exposure, posterior_means: { lowest: Math.min(...m), highest: Math.max(...m) }, interval_95: { lower: Math.min(...by_prior.map((x) => x.interval_95[0])), upper: Math.max(...by_prior.map((x) => x.interval_95[1])) }, by_prior, observed_rate: sig(events / exposure), assumes: "a constant rate and independent events" });
}

/**
 * Seeded simulation of P(price falls by at least `fall` at the horizon) under a
 * driftless log-normal, next to its closed form. The simulation earns trust
 * only if it reproduces the reference.
 */
export function simulatedBreach({ sigma, periods, fall, draws, seed }, { hypothesis, dataFrom }) {
  const g = gate(hypothesis, "simulated_breach", dataFrom); if (!g.ok) return g.out;
  if (!(sigma > 0 && Number.isSafeInteger(periods) && periods >= 1 && Number.isSafeInteger(draws) && fall > 0 && fall < 1 && draws >= 1000 && Number.isSafeInteger(seed))) throw new RangeError("simulation_inputs");
  const sd = sigma * Math.sqrt(periods), cut = Math.log(1 - fall), exact = normalCdf((cut + (sd * sd) / 2) / sd), r = prng(seed); let hits = 0;
  for (let i = 0; i < draws; i++) { let x = 0; for (let k = 0; k < periods; k++) x += sigma * r.normal() - (sigma * sigma) / 2; if (x <= cut) hits++; }
  const p = hits / draws, se = Math.sqrt((exact * (1 - exact)) / draws), agrees = Math.abs(p - exact) <= 4 * se + 1 / draws, thin = hits < 30;
  return deepFreeze({ state: agrees && !thin ? "estimated" : "abstained", ...(agrees ? thin ? { reason: "too_few_simulated_events" } : {} : { reason: "simulation_disagrees_with_closed_form" }), evidence_class: "hypothesis", modelled_probability: sig(p), closed_form: sig(exact), standard_error: sig(se), hits, draws, seed, hypothesis: hypothesis.id, caution: "A probability under a log-normal model, not an observed frequency. Real tails are usually heavier." });
}
