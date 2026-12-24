import test from "node:test";
import assert from "node:assert/strict";
import { auc, brier, folds, rowProblems, survivorshipGaps, walkForward } from "../../src/validation/walk-forward.mjs";

const DAY = 86_400, iso = (d) => new Date(Date.UTC(2025, 0, 1) + d * DAY * 1000).toISOString().replace(".000Z", "Z");
// Twenty invented entities seen every 10 days; labels are known 30 days later.
const names = Array.from({ length: 20 }, (_, i) => `e${String(i).padStart(2, "0")}`);
const cohort = { members: names.map((entity, i) => ({ entity, eligible_from: iso(0), delisted_at: i === 3 ? iso(95) : null })) };
const make = () => { const rows = []; for (let d = 0; d < 200; d += 10) names.forEach((entity, i) => { if (i === 3 && d >= 95) return; const stress = d >= 150; rows.push({ entity, as_of: iso(d), features_known_at: iso(d), label_known_at: iso(d + 30), label: (i * 7 + d / 10) % (stress ? 2 : 5) === 0 ? 1 : 0, window: stress ? "stress" : "quiet", risk: i }); }); return rows; };
const plan = { test_starts: [iso(100), iso(150)], test_length_s: 50 * DAY, embargo_s: 5 * DAY };
const incumbent = () => "0.2";

test("training uses only labels known before the test window, less the embargo", () => {
  const rows = make(), [f] = folds(rows, plan);
  assert.ok(f.train.length && f.embargoed);
  assert.ok(f.train.every((r) => Date.parse(r.label_known_at) + 5 * DAY * 1000 <= Date.parse(iso(100))));
  assert.equal(f.train.length + f.embargoed, rows.filter((r) => r.as_of < iso(100)).length);
  assert.ok(folds(rows, { ...plan, embargo_s: 0 })[0].train.length > f.train.length);
  assert.throws(() => folds(rows, { ...plan, embargo_s: undefined })); assert.throws(() => folds(rows, { ...plan, test_starts: [iso(100), iso(120)] }));
});
test("future features, impossible label times and dropped entities are refused", () => {
  const rows = make();
  assert.deepEqual(rowProblems(rows), []); assert.deepEqual(survivorshipGaps(rows, cohort), []);
  assert.match(rowProblems([{ ...rows[0], features_known_at: iso(1) }])[0], /future_feature/);
  assert.match(rowProblems([{ ...rows[0], label_known_at: iso(0) }])[0], /label_time_invalid/);
  assert.match(rowProblems([rows[0], rows[0]])[0], /duplicate_row/);
  const survivors = rows.filter((r) => r.entity !== "e03");
  assert.ok(survivorshipGaps(survivors, cohort).length === 10);
  assert.equal(walkForward({ rows: survivors, cohort, plan, predictors: { incumbent }, min_events: 5 }).status, "blocked");
  assert.ok(walkForward({ rows, cohort, plan, predictors: { candidate: incumbent }, min_events: 5 }).problems.includes("incumbent_baseline_missing"));
});
test("quiet and stress windows are reported apart, beside the naive and incumbent baselines", () => {
  const r = walkForward({ rows: make(), cohort, plan, predictors: { incumbent, perfect: (_t, row) => ((row.risk * 7 + (Date.parse(row.as_of) - Date.parse(iso(0))) / (DAY * 1e4)) % (row.window === "stress" ? 2 : 5) === 0 ? "1" : "0") }, min_events: 5 });
  assert.equal(r.status, "completed"); assert.deepEqual(Object.keys(r.windows), ["quiet", "stress"]);
  for (const w of [r.overall, r.windows.quiet, r.windows.stress]) { assert.equal(w.status, "measured"); assert.deepEqual(Object.keys(w.metrics), ["incumbent", "naive", "perfect"]); assert.equal(w.metrics.perfect.brier, "0.000000"); assert.equal(w.metrics.perfect.auc, "1.000000"); assert.equal(w.metrics.incumbent.auc, "0.500000"); }
  assert.ok(Number(r.windows.stress.metrics.incumbent.brier) > Number(r.windows.quiet.metrics.incumbent.brier));
});
test("a predictor never sees the label", () => { walkForward({ rows: make(), cohort, plan, predictors: { incumbent: (_t, row) => { assert.equal(row.label, null); return "0.1"; } }, min_events: 1 }); });
test("too few events or a missing class gives no number", () => {
  const rows = make().map((r) => ({ ...r, label: 0 })), r = walkForward({ rows, cohort, plan, predictors: { incumbent }, min_events: 1 });
  assert.equal(r.overall.status, "insufficient_events"); assert.equal(r.overall.metrics, null);
  const open = walkForward({ rows: make().map((x) => (x.as_of >= iso(100) ? { ...x, label: null } : x)), cohort, plan, predictors: { incumbent }, min_events: 1 });
  assert.equal(open.status, "no_usable_fold");
  assert.equal(auc([["0.1", 1]]), null); assert.equal(auc([["0.1", 1], ["0.1", 0], ["0.05", 0]]).toString(), "3/4"); assert.equal(brier([["0.5", 1], ["0", 0]]).toString(), "1/8");
});
