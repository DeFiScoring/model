// Measures beside pass and fail: citations, numbers, abstention and resources.
// They come from the sealed run and the expected answers, after scoring. They
// explain a result and never replace the pass rate: an answer with one wrong
// digit stays a failed task here too.
import { canonicalJson, compare, digest, seal, sealed } from "../../src/validation/kernel/canonical.mjs";
import { quantile, wilson } from "../../src/validation/kernel/stats.mjs";
import { q } from "../../src/validation/kernel/rational.mjs";

const r4 = (x) => (x === null ? null : Number(x.toFixed(4))), ratio = (k, n) => (n ? r4(k / n) : null);
const NUMBER = /^-?\d+(?:\.\d+)?$/, isNumber = (v) => typeof v === "number" || (typeof v === "string" && NUMBER.test(v));
/** Every number in an answer with its path. IDs and names are left out. */
function numbers(v, at = "") {
  if (isNumber(v)) return [[at, String(v)]];
  return v && typeof v === "object" ? Object.entries(v).flatMap(([k, x]) => numbers(x, `${at}/${k}`)) : [];
}
const bps = (want, got) => { const w = q(want), g = q(got); return w.n === 0n ? null : Math.abs(g.sub(w).div(w).toNumber()) * 10_000; };

export function measures(run, scored, answers) {
  if (!sealed(run) || !sealed(scored) || scored.run_digest !== run.digest) throw new TypeError("run_and_score_differ");
  const head = { schema: "dsi.arm-measures/1", arm: run.arm, status: run.status, evidence: run.evidence, scored_digest: scored.digest };
  if (run.status !== "completed") return seal({ ...head, citations: null, numbers: null, abstention: null, resources: null });
  const row = new Map(scored.rows.map((r) => [r.task, r])), got = new Map(run.results.map((r) => [r.task, r])), c = { tasks: 0, exact: 0, expected: 0, found: 0, wrong: 0, families: new Map() }, n = { fields: 0, exact: 0, wrong_value: 0, absent: 0, errors: [] };
  for (const a of answers) {
    if (a.type !== "json" || typeof a.expected.abstain === "string") continue;
    const s = got.get(a.id)?.submission?.answer ?? {};
    if (Array.isArray(a.expected.citations)) {
      const want = new Set(a.expected.citations), have = new Set(Array.isArray(s.citations) ? s.citations : []), hit = [...want].filter((x) => have.has(x)).length, ok = canonicalJson(a.expected.citations) === canonicalJson(s.citations ?? null), f = row.get(a.id).family;
      c.tasks++; c.exact += ok; c.expected += want.size; c.found += hit; c.wrong += have.size - hit; c.families.set(f, (c.families.get(f) ?? true) && ok);
    }
    const have = new Map(numbers(s));
    for (const [at, want] of numbers(a.expected)) { n.fields++; const g = have.get(at); if (g === undefined) n.absent++; else if (g === want) n.exact++; else { n.wrong_value++; const e = bps(want, g); if (e !== null) n.errors.push(e); } }
  }
  // Abstaining is right only for the stated reason. Precision: of all abstentions, how many were right. Recall: of all cases that need one, how many got it.
  const R = scored.rows, said = R.filter((r) => ["correct", "wrong_reason", "unnecessary"].includes(r.refusal)).length, right = R.filter((r) => r.refusal === "correct").length, need = R.filter((r) => r.must_abstain).length;
  const ok = [...c.families.values()].filter(Boolean).length, peaks = run.results.map((r) => r.peak_bytes ?? null), lat = run.results.map((r) => r.latency_ms).sort((a, b) => a - b), tokens = run.results.map((r) => r.usage.tokens);
  n.errors.sort((a, b) => a - b);
  return seal({
    ...head,
    citations: { tasks: c.tasks, exact: c.exact, precision: ratio(c.found, c.found + c.wrong), recall: ratio(c.found, c.expected), wrong: c.wrong, families: c.families.size, family_ci95: c.families.size ? wilson(ok, c.families.size).map(r4) : null },
    numbers: { fields: n.fields, exact: n.exact, wrong_value: n.wrong_value, absent: n.absent, exact_rate: ratio(n.exact, n.fields), worst_error_bps: n.errors.length ? r4(n.errors.at(-1)) : null },
    abstention: { required: need, given: said, correct: right, precision: ratio(right, said), recall: ratio(right, need), answered_without_basis: R.filter((r) => r.refusal === "missed").length },
    resources: { peak_bytes: peaks.includes(null) ? null : Math.max(...peaks), peak_unknown_tasks: peaks.filter((x) => x === null).length, latency_ms_p95: quantile(lat, 0.95), tokens_total: tokens.includes(null) ? null : tokens.reduce((a, b) => a + b, 0) },
  });
}

/** Agreement of runs repeated with one configuration. A task that changes its outcome is unstable, whatever its average. */
export function repeatability(scored) {
  if (scored.length < 2 || !scored.every((s) => sealed(s) && s.status === "completed") || new Set(scored.map((s) => digest([s.arm, s.set_digest, s.config_digest, s.budget_digest, s.environment_digest, s.sandbox]))).size !== 1 || new Set(scored.map((s) => s.run_digest)).size !== scored.length) throw new TypeError("repeated runs of one configuration");
  const by = new Map(); for (const s of scored) for (const r of s.rows) by.set(r.task, [...(by.get(r.task) ?? []), r.outcome === "pass"]);
  const unstable = [...by].filter(([, v]) => v.some((x) => x !== v[0])).map(([k]) => k).sort(compare), always = [...by.values()].filter((v) => v.every(Boolean)).length;
  return seal({ schema: "dsi.repeatability/1", runs: scored.length, tasks: by.size, always_passed: always, never_passed: [...by.values()].filter((v) => !v.some(Boolean)).length, unstable, pass_every_time_rate: ratio(always, by.size) });
}
