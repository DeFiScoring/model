// Scores verdicts against labels, per incident family.
//
// Unit of recall: one label (an incident on one subject). Unit of precision:
// one alarm, a run of verdicts with one attributed category on one subject.
// Verdicts are categories and not probabilities, so calibration means only
// this: how often is an alarm right at each stated certainty?
import { compare, digest } from "../../lib/canonical.mjs";
import { calibrate } from "./calibrate.mjs";
import { ABSTAINED } from "./classify.mjs";
import { configure } from "./config.mjs";
import { createEngine } from "./engine.mjs";
import { fixed, ppm, subjectKey, time } from "./observation.mjs";

/** Runs one scenario from calibration to the last tick. */
export function runScenario(x, over = {}) {
  const config = configure(over), calibration = calibrate(x.records, { ...x.calibration, config }), events = [];
  const engine = createEngine({ calibration, config: over, start: x.start, onEvent: (e) => events.push(e) }), t0 = time(x.start);
  engine.prime(x.records);
  for (const r of x.records) if (time(r.first_known_at) > t0) engine.push(r);
  engine.advance(x.end);
  return { events, digest: engine.digest(), stats: engine.stats(), calibration: calibration.digest, tick_ms: config.tick_ms };
}

/**
 * The usual simple monitor, as a comparison: one main feed, one check feed,
 * fixed limits. It knows nothing about upstreams, chains, models or history.
 */
export function fixedThreshold(x, { move_ppm = 20_000, apart_ppm = 20_000, silent_ticks = 3, tick_ms = 60_000 } = {}) {
  const events = [], keys = [...new Set(x.records.filter((r) => r.type === "observation").map(subjectKey))].sort(compare);
  for (const key of keys) {
    const rows = x.records.filter((r) => r.type === "observation" && subjectKey(r) === key).map((r) => ({ p: r.provider, known: time(r.first_known_at), eff: time(r.effective_at), n: r.value === null ? null : fixed(r.value) })).sort((a, b) => a.known - b.known);
    const [main, check] = [...new Set(rows.map((r) => r.p))].sort(compare), last = {}; let i = 0, before = null;
    for (let T = time(x.start) + tick_ms; T <= time(x.end); T += tick_ms) {
      for (; i < rows.length && rows[i].known <= T; i++) if (rows[i].n !== null) last[rows[i].p] = rows[i];
      const a = last[main], b = last[check]; let category = "none";
      if (!a || T - a.known > silent_ticks * tick_ms) category = "provider_incident";
      else if (b && Math.abs(ppm(a.n, b.n)) > apart_ppm) category = "provider_incident";
      else if (before !== null && Math.abs(ppm(a.n, before)) > move_ppm) category = "legitimate_change";
      if (a) before = a.n;
      events.push({ kind: "verdict", subject: key, at: new Date(T).toISOString(), category, cause: null, certainty: null, findings: [] });
    }
  }
  return { events, digest: digest(events), tick_ms };
}

const attributed = (c) => c !== "none" && !ABSTAINED.includes(c);
/** Compares one run with its labels. `settle` ticks after a label belong to it: windows empty with a delay. */
export function score(x, run, { settle = 12 } = {}) {
  const tick = run.tick_ms, verdicts = run.events.filter((e) => e.kind === "verdict"), alarms = [], labels = [], quiet = { ticks: 0, alarmed: 0, abstained: 0 };
  for (const key of [...new Set(verdicts.map((v) => v.subject))].sort(compare)) {
    const mine = verdicts.filter((v) => v.subject === key), truth = x.labels.filter((l) => l.subject === key).map((l) => ({ ...l, a: time(l.from), b: time(l.to), ok: [l.category, ...(l.accept ?? [])] }));
    for (const v of mine) {
      const t = time(v.at);
      if (!truth.some((l) => t > l.a && t <= l.b + settle * tick)) { quiet.ticks++; if (attributed(v.category)) quiet.alarmed++; else if (v.category !== "none") quiet.abstained++; }
      const last = alarms.at(-1);
      if (attributed(v.category)) { if (last?.key === key && last.category === v.category && last.to === t - tick) last.to = t; else alarms.push({ key, category: v.category, from: t, to: t, certainty: v.certainty }); }
    }
    for (const l of truth) {
      const inside = mine.filter((v) => time(v.at) > l.a && time(v.at) <= l.b + tick), hit = inside.find((v) => l.ok.includes(v.category)), first = inside.find((v) => v.category !== "none"), beside = inside.find((v) => v.findings.some((f) => l.ok.includes(f.category)));
      const after = l.corrected_at === undefined ? null : run.events.filter((e) => e.kind === "restatement" && e.subject === key && e.after && time(e.at) > l.a && time(e.at) <= l.b).map((e) => e.after.category);
      labels.push({
        family: x.family, seed: x.seed, subject: key, category: l.category, detected: Boolean(hit), only_beside: !hit && Boolean(beside), latency_ticks: hit ? (time(hit.at) - l.a) / tick : null, first_sign_ticks: first ? (time(first.at) - l.a) / tick : null,
        ticks: inside.length, right: inside.filter((v) => l.ok.includes(v.category)).length, abstained: inside.filter((v) => ABSTAINED.includes(v.category)).length, wrong: inside.filter((v) => attributed(v.category) && !l.ok.includes(v.category)).length,
        cause_right: l.causes && hit ? inside.some((v) => l.causes.includes(v.cause)) : null, corrected: after === null ? null : after.length > 0 && after.at(-1) === l.corrected,
      });
    }
    for (const a of alarms.filter((y) => y.key === key)) { const near = truth.filter((l) => a.from <= l.b + settle * tick && a.to > l.a); a.right = near.some((l) => l.ok.includes(a.category)); a.where = near.length ? "incident" : "quiet"; a.family = x.family; }
  }
  return { labels, alarms, quiet: { family: x.family, ...quiet } };
}

/** 95% Wilson interval. Cases of one family share a design, so it is optimistic: read it as a lower bound on the uncertainty. */
export function interval(k, n) {
  if (!n) return null;
  const z = 1.959964, p = k / n, d = 1 + (z * z) / n, c = (p + (z * z) / (2 * n)) / d, h = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d;
  return [round(Math.max(0, c - h)), round(Math.min(1, c + h))];
}
const round = (x) => (x === null ? null : Math.round(x * 1000) / 1000);
const ratio = (k, n) => ({ k, n, rate: n ? round(k / n) : null, ci95: interval(k, n) });
const middle = (xs) => { const s = xs.filter((x) => x !== null).sort((a, b) => a - b); return s.length ? s[Math.floor((s.length - 1) / 2)] : null; };
const count = (xs, f) => xs.reduce((a, x) => a + f(x), 0);

export function summarize(scores) {
  const labels = scores.flatMap((s) => s.labels), alarms = scores.flatMap((s) => s.alarms), quiet = scores.map((s) => s.quiet);
  const block = (L, A, Q) => {
    const ticks = count(L, (l) => l.ticks), fixedUp = L.filter((l) => l.corrected !== null), causes = L.filter((l) => l.cause_right !== null);
    return {
      recall: ratio(L.filter((l) => l.detected).length, L.length), false_negative_rate: L.length ? round(1 - L.filter((l) => l.detected).length / L.length) : null, found_only_beside: L.filter((l) => l.only_beside).length,
      precision: ratio(A.filter((a) => a.right).length, A.length), false_positive_rate: ratio(count(Q, (q) => q.alarmed), count(Q, (q) => q.ticks)),
      latency_ticks: { median: middle(L.map((l) => l.latency_ticks)), max: L.reduce((m, l) => (l.latency_ticks === null ? m : Math.max(m ?? 0, l.latency_ticks)), null) },
      abstention_in_incidents: ratio(count(L, (l) => l.abstained), ticks), abstention_in_quiet: ratio(count(Q, (q) => q.abstained), count(Q, (q) => q.ticks)), wrong_ticks: ratio(count(L, (l) => l.wrong), ticks),
      cause_named: ratio(causes.filter((l) => l.cause_right).length, causes.length), correction_accuracy: ratio(fixedUp.filter((l) => l.corrected).length, fixedUp.length),
    };
  };
  const families = [...new Set(quiet.map((q) => q.family))].sort(compare), kinds = [...new Set([...labels.map((l) => l.category), ...alarms.map((a) => a.category)])].sort(compare);
  return {
    scenarios: scores.length, overall: block(labels, alarms, quiet),
    by_category: Object.fromEntries(kinds.map((c) => [c, { recall: ratio(labels.filter((l) => l.category === c && l.detected).length, labels.filter((l) => l.category === c).length), precision: ABSTAINED.includes(c) ? null : ratio(alarms.filter((a) => a.category === c && a.right).length, alarms.filter((a) => a.category === c).length) }])),
    by_family: Object.fromEntries(families.map((f) => [f, block(labels.filter((l) => l.family === f), alarms.filter((a) => a.family === f), quiet.filter((q) => q.family === f))])),
    by_certainty: Object.fromEntries(["high", "limited"].map((c) => [c, ratio(alarms.filter((a) => a.certainty === c && a.right).length, alarms.filter((a) => a.certainty === c).length)])),
  };
}

/** Ticks by which `ours` names an incident correctly before `other` shows any sign of it. Both must see it. */
export function leadTime(ours, other) {
  const key = (l) => `${l.family}|${l.seed}|${l.subject}|${l.category}`, theirs = new Map(other.flatMap((s) => s.labels).map((l) => [key(l), l])), leads = []; let only_ours = 0, only_other = 0;
  for (const l of ours.flatMap((s) => s.labels)) { const o = theirs.get(key(l))?.first_sign_ticks ?? null; if (l.latency_ticks !== null && o !== null) leads.push(o - l.latency_ticks); else if (l.latency_ticks !== null) only_ours++; else if (o !== null) only_other++; }
  return { both: leads.length, median_lead_ticks: middle(leads), earlier: leads.filter((x) => x > 0).length, same: leads.filter((x) => x === 0).length, later: leads.filter((x) => x < 0).length, only_ours, only_other };
}
