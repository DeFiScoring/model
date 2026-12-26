// Measures the planner on a synthetic backlog with known answers. The results describe the synthetic data, not a real backlog.
import { digest } from "../lib/canonical.mjs";
import { contentDigest, normalize, sourceProblem } from "./records.mjs";
import { LIMITS, reconcile } from "./reconcile.mjs";
import { relatedIn } from "./related.mjs";
import { proposeChanges } from "./changes.mjs";
import { backlogItems, schedule } from "./schedule.mjs";
import { similarPairs } from "./similar.mjs";
import { LEVELS, generate, random } from "./synthetic.mjs";

const r4 = (n) => Math.round(n * 1e4) / 1e4;
/** null where a share has no denominator, so an empty case cannot look perfect. */
export function score(found, wanted) {
  const f = new Set(found), w = new Set(wanted), hit = [...f].filter((x) => w.has(x)).length;
  return { found: f.size, wanted: w.size, correct: hit, precision: f.size ? r4(hit / f.size) : null, recall: w.size ? r4(hit / w.size) : null };
}
const pairKey = (a, b) => `${Math.min(a, b)}-${Math.max(a, b)}`;

/** Pairs where both issues are closed are left out, as in the report. */
export function duplicateScores(snapshot, truth, { method, min, pairs = null }) {
  const open = new Set(snapshot.issues.filter((x) => x.state === "open").map((x) => x.number));
  // Two duplicates of one original are duplicates of each other.
  const root = new Map(truth.duplicates.map(([a, b]) => [b, a])), groups = Map.groupBy([...new Set(truth.duplicates.flat())], (n) => root.get(n) ?? n), wanted = [];
  for (const g of groups.values()) for (let i = 0; i < g.length; i++) for (const y of g.slice(i + 1)) if (open.has(g[i]) || open.has(y)) wanted.push(pairKey(g[i], y));
  const found = (pairs ?? similarPairs(snapshot.issues, { method, min })).filter((p) => p.score >= (min ?? 0)).filter((p) => open.has(p.a) || open.has(p.b)).map((p) => pairKey(p.a, p.b));
  // Recall by how much the text of a duplicate was changed.
  const recall = Object.fromEntries(LEVELS.map((l) => { const w = truth.duplicates.filter(([a, b]) => truth.levels[b] === l && (open.has(a) || open.has(b))).map(([a, b]) => pairKey(a, b)); return [l, score(w.filter((k) => found.includes(k)), w).recall]; }));
  return { ...score(found, wanted), recall_by_level: recall };
}

/** How often the original of a duplicate is among the first 1, 3 and 5 issues to read, by how much its text was changed. */
export function relatedScores(snapshot, truth) {
  const look = relatedIn(snapshot), at = Object.fromEntries(LEVELS.map((l) => [l, []]));
  for (const [a, b] of truth.duplicates) { const i = look(b, { limit: 5 }).candidates.findIndex((c) => c.number === a); at[truth.levels[b]].push(i < 0 ? Infinity : i); }
  return Object.fromEntries(Object.entries({ ...at, all: Object.values(at).flat() }).map(([l, v]) => [l, { duplicates: v.length, ...Object.fromEntries([1, 3, 5].map((k) => [`first_${k}`, v.length ? r4(v.filter((i) => i < k).length / v.length) : null])) }]));
}

/** Tries limits on development data only and returns the one with the best F1. */
export function chooseLimit({ seed = 101, issues = 1000, method = "structural" } = {}) {
  const g = generate({ seed, issues, pulls: 10, split: "development" }), { snapshot } = normalize(g.input(null)), rows = [], pairs = similarPairs(snapshot.issues, { method, min: 0.3 });
  for (let m = 30; m <= 90; m += 2) { const s = duplicateScores(snapshot, g.truth, { method, min: m / 100, pairs }); rows.push({ min: m / 100, ...s, f1: s.precision && s.recall ? r4((2 * s.precision * s.recall) / (s.precision + s.recall)) : 0 }); }
  return rows.reduce((a, b) => (b.f1 > a.f1 ? b : a));
}

/** Input in another order, read at another time, is the same backlog. */
function shuffled(input, seed) {
  const r = random(seed), mix = (l) => { const a = [...l]; for (let i = a.length - 1; i > 0; i--) { const j = r.int(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  return { ...input, observed_at: new Date(Date.parse(input.observed_at) + 3_600_000).toISOString(), issues: { ...input.issues, items: mix(input.issues.items) }, pulls: { ...input.pulls, items: mix(input.pulls.items) } };
}

export function evaluate({ generated, input, facts }) {
  const { truth } = generated, { snapshot } = normalize(input), { report, digest: d } = reconcile(snapshot, facts, {}), at = snapshot.observed_at;
  const of = (kind, status) => report.findings.filter((f) => f.kind === kind && (!status || f.status === status)), first = (f) => f.subjects[0].number;
  const states = Object.entries(truth.state), done = states.filter(([, s]) => s === "implemented").map(([n]) => Number(n));
  // A verified "already implemented" is what a person could take as a reason to close.
  const closable = of("already_implemented", "verified").map(first), wrong = closable.filter((n) => !done.includes(n));
  const naive = snapshot.issues.filter((x) => x.state === "open" && snapshot.pulls.some((p) => p.state === "merged" && p.links.closes.includes(x.number))).map((x) => x.number);
  const edges = (m) => Object.entries(m).flatMap(([a, l]) => l.map((b) => `${a}>${b}`));
  const parsed = Object.fromEntries(snapshot.issues.map((x) => [x.number, x.parsed.depends_on.map((y) => y.number)]));
  const refs = report.findings.flatMap((f) => f.evidence), check = (r) => sourceProblem(r, { snapshot, cite: facts ? (c) => facts.check(c) : null });
  const bad = refs.filter((r) => check(r) !== null).length;
  const github = refs.filter((r) => r.kind === "github" && r.end > r.start), altered = github.map((r) => ({ ...r, end: r.end - 1 })), missed = altered.filter((r) => check(r) === null).length;
  const again = normalize(shuffled(input, 7)).snapshot, second = reconcile(again, facts, { at }), changes = proposeChanges(snapshot, report), items = backlogItems(snapshot), plan = schedule(items.items, { external: items.external }), items2 = backlogItems(again);
  const dup = duplicateScores(snapshot, truth, { method: "structural", min: LIMITS.duplicate }), open = snapshot.issues.filter((x) => x.state === "open").length, n = snapshot.issues.length;
  return {
    records: { issues: n, pulls: snapshot.pulls.length },
    duplicates: { reported: dup, exact: duplicateScores(snapshot, truth, { method: "exact" }), lexical: duplicateScores(snapshot, truth, { method: "lexical", min: LIMITS.duplicate }) },
    related: relatedScores(snapshot, truth),
    closure: { recommended_by_engine: changes.changes.changes.filter((c) => c.state.after !== c.state.before).length, implemented_verified: score(closable, done), wrong_if_closed: wrong.length, link_only_baseline: score(naive, done) },
    dependencies: { edges: score(edges(parsed), edges(truth.dependencies)), cycles_planted: truth.cycles.length, cycles_found_containing_planted: truth.cycles.filter((c) => of("circular_dependency").some((f) => c.every((m) => f.subjects.some((s) => s.number === m)))).length, broken: score(of("missing_dependency", "verified").filter((f) => f.reason === "referenced_item_does_not_exist").map((f) => `${first(f)}>${f.detail.number}`), truth.broken.filter(([a]) => truth.state[a] !== "closed").map(([a, b]) => `${a}>${b}`)) },
    reopened: score(of("reopened_regression", "verified").map(first), states.filter(([, s]) => s === "reopened").map(([m]) => Number(m))),
    citations: { checked: refs.length, unresolved: bad, findings_without_source: report.findings.filter((f) => !f.evidence.length).length, altered: altered.length, altered_accepted: missed },
    reproducible: { backlog: contentDigest(snapshot) === contentDigest(again), report: d === second.digest, plan: digest(plan.plan) === digest(schedule(items2.items, { external: items2.external }).plan) },
    reviewer: { findings: report.findings.length, per_open_issue: r4(report.findings.length / open), pairs_to_read: dup.found, pairs_without_tool: (n * (n - 1)) / 2, pairs_read_per_duplicate_found: dup.correct ? r4(dup.found / dup.correct) : null },
    digest: d,
  };
}
