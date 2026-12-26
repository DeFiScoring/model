// Turns findings into proposed issue and milestone changes, as a local diff. There is no function here that could publish one.
import { compare, digest } from "../lib/canonical.mjs";
import { contentDigest } from "./records.mjs";

export const CHANGES = "dsi.backlog-changes.v1";
const REVIEW = "needs-review";
/** The reviewed fields of an issue as lines, so that a change to any of them shows up in one diff. */
const face = (x) => [`milestone: ${x.milestone ?? "none"}`, `labels: ${x.labels.join(", ") || "none"}`, "", ...x.body.split("\n")];

const ADD = {
  missing_acceptance_criteria: () => ["", "## Acceptance criteria", "", "- [ ] UNKNOWN: a person must state a testable result."],
  missing_dependency_information: () => ["", "**Depends on** · UNKNOWN: name the issues, or write none."],
  missing_ownership: (f) => (f.reason === "no_owned_path_named" ? ["", "Owned paths · UNKNOWN: name the directory and its owner."] : null),
};

/** Every member of a cycle or a collision has the problem, so each one is marked. Elsewhere the first subject has it. */
const members = (f) => ({ duplicate_issue: 2, circular_dependency: Infinity, multiple_writers: Infinity }[f.kind] ?? 1);
/** These say nothing against the issue itself. */
const QUIET = ["blocked_issue", "existing_pull_request", "missing_named_part"];

/** Only verified gaps change text. Everything else asks for a review and names the reason. */
export function proposeChanges(snapshot, report) {
  const by = new Map();
  for (const f of report.findings) for (const s of f.subjects.filter((x) => x.type === "issue").slice(0, members(f))) if (!QUIET.includes(f.kind)) (by.get(s.number) ?? by.set(s.number, []).get(s.number)).push(f);
  const changes = [];
  for (const x of snapshot.issues.filter((i) => by.has(i.number))) {
    const findings = by.get(x.number), after = structuredClone({ milestone: x.milestone, labels: x.labels, body: x.body }), extra = [];
    for (const f of findings) if (f.status === "verified" && ADD[f.kind]) extra.push(...(ADD[f.kind](f) ?? []));
    // The text here is not the text on GitHub when something was removed from it. A diff of it would not apply.
    const exact = !x.altered && !x.truncated;
    after.body = extra.length && exact ? `${x.body.replace(/\n+$/, "")}\n${extra.join("\n")}` : x.body;
    after.labels = [...new Set([...x.labels, REVIEW])].sort(compare);
    changes.push({
      issue: x.number, before_digest: digest({ milestone: x.milestone, labels: x.labels, source_sha256: x.source_sha256 }), state: { before: x.state, after: x.state }, assigned: "unchanged",
      rationale: findings.map((f) => ({ finding: f.id, kind: f.kind, status: f.status, reason: f.reason, subjects: f.subjects, evidence: f.evidence })), diff: exact ? unified(`issue-${x.number}`, face(x), face({ ...x, ...after })) : unified(`issue-${x.number}`, face({ ...x, body: "" }), face({ ...x, ...after, body: "" })),
      body: exact ? "in_diff" : "not_exact_so_append_only", append: exact ? [] : extra,
      question: f0(findings),
    });
  }
  const milestones = report.findings.filter((f) => f.kind === "milestone_order").map((f) => ({ finding: f.id, issue: f.subjects[0].number, dependency: f.subjects[1].number, current: f.detail.milestone, dependency_milestone: f.detail.dependency_milestone, proposal: `Move issue ${f.subjects[0].number} to ${f.detail.dependency_milestone} or later, or move issue ${f.subjects[1].number} to ${f.detail.milestone} or earlier.`, evidence: f.evidence }));
  const out = { schema: CHANGES, repo: snapshot.repo, inputs: { backlog: contentDigest(snapshot), report: digest(report) }, publish: false, approved: false, changes, milestones };
  return { changes: out, digest: digest(out) };
}
const ASK = {
  duplicate_issue: "Are these the same work? If so, which one stays?", already_implemented: "Does the merged work meet every criterion?", partially_implemented: "What remains, and is it still wanted?", circular_dependency: "Which dependency can be removed?",
  multiple_writers: "Who writes first, or how is the path divided?", conflicting_ownership: "Which issue owns the path?", stale_plan: "Does the plan still hold at the current revision?", reopened_regression: "Which test would have caught this?", missing_dependency: "What replaces the missing item?", milestone_order: "Which milestone is right?",
};
const f0 = (findings) => [...new Set(findings.map((f) => ASK[f.kind]).filter(Boolean))];

/** A unified diff with three lines of context. The common start and end are matched, and the middle is replaced. */
export function unified(name, a, b, context = 3) {
  const hunks = [];
  // Changes here are one header line and an added tail, so each run of unequal lines is found from both ends.
  let s = 0; while (s < a.length && s < b.length && a[s] === b[s]) s++;
  const parts = [];
  if (s === a.length && s === b.length) return "";
  let i = s, j = s;
  while (i < a.length || j < b.length) {
    let k = 0; while (i + k < a.length && j + k < b.length && a[i + k] === b[j + k]) k++;
    if (k) { i += k; j += k; continue; }
    const start = [i, j];
    // The next equal line on both sides, nearest first.
    let found = null;
    for (let d = 1; !found && d <= a.length - i + b.length - j; d++) for (let p = 0; p <= d; p++) if (i + p < a.length && j + d - p < b.length && a[i + p] === b[j + d - p] && a[i + p] !== "") { found = [i + p, j + d - p]; break; }
    [i, j] = found ?? [a.length, b.length];
    while (i > start[0] && j > start[1] && a[i - 1] === b[j - 1]) { i--; j--; }
    parts.push({ a: [start[0], i], b: [start[1], j] });
  }
  for (const p of parts) { const last = hunks.at(-1); if (last && p.a[0] - last.at(-1).a[1] <= 2 * context) last.push(p); else hunks.push([p]); }
  const out = [`--- a/${name}`, `+++ b/${name}`];
  for (const h of hunks) {
    const from = Math.max(0, h[0].a[0] - context), to = Math.min(a.length, h.at(-1).a[1] + context), shift = h[0].b[0] - h[0].a[0], lines = [];
    let at = from;
    for (const p of h) { while (at < p.a[0]) lines.push(` ${a[at++]}`); while (at < p.a[1]) lines.push(`-${a[at++]}`); for (let q = p.b[0]; q < p.b[1]; q++) lines.push(`+${b[q]}`); }
    while (at < to) lines.push(` ${a[at++]}`);
    const na = lines.filter((l) => l[0] !== "+").length, nb = lines.filter((l) => l[0] !== "-").length;
    out.push(`@@ -${na ? from + 1 : from},${na} +${nb ? from + shift + 1 : from + shift},${nb} @@`, ...lines);
  }
  return `${out.join("\n")}\n`;
}
