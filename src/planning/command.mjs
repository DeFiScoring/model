import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { pretty, sha256 } from "../lib/canonical.mjs";
import { checkOwnership } from "../repo/check.mjs";
import { catalog } from "./catalog.mjs";
import { proposeChanges } from "./changes.mjs";
import { evaluate } from "./evaluate.mjs";
import { hotspots } from "./history.mjs";
import { fromConnector, normalize } from "./records.mjs";
import { reconcile } from "./reconcile.mjs";
import { relatedIssues } from "./related.mjs";
import { renderChanges, renderPlan, renderReport, renderSpec } from "./render.mjs";
import { readRepository } from "./repository.mjs";
import { backlogItems, schedule } from "./schedule.mjs";
import { buildSpec, reach, specProblems } from "./spec.mjs";
import { buildRepository, generate, REPO } from "./synthetic.mjs";

export const name = "plan";
export const summary = "Offline planning: plan records|report|spec|schedule|changes|impact|history|related|bench [--backlog FILE] [--repo DIR --name OWNER/REPO --rev REV [--index FILE]] [--ownership FILE] [--reference OWNER/REPO=DIR@REV] [--issue N] [--limit N] [--kind K] [--at UTC] [--writers N] [--markdown] [TARGET...]";
const ACTIONS = ["records", "report", "spec", "schedule", "changes", "impact", "history", "related", "bench"];

const json = (p) => { try { return JSON.parse(readFileSync(p, "utf8")); } catch { return fail("usage", "unreadable_input"); } };
const whole = (s, code) => (/^\d{1,9}$/.test(s) ? Number(s) : fail("usage", code));

/** The file that `dsi index` (#9) stores: a digest line, then the index and its build facts. */
function readIndex(file) {
  let text; try { text = readFileSync(file, "utf8"); } catch { return fail("usage", "unreadable_input"); }
  const at = text.indexOf("\n"), body = text.slice(at + 1);
  if (!/^[0-9a-f]{64}$/.test(text.slice(0, Math.max(0, at)))) fail("usage", "bad_index");
  if (sha256(body) !== text.slice(0, at)) fail("drift", "index_digest_mismatch");
  return JSON.parse(body).index ?? fail("usage", "bad_index");
}

/** Reads files and Git objects, and prints. It has no way to publish. */
export function run(argv, io) {
  const s = { type: "string" };
  const { values: v, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { backlog: s, repo: s, name: s, rev: s, index: s, ownership: s, issue: s, kind: s, at: s, writers: s, seed: s, records: s, limit: s, title: s, reference: { type: "string", multiple: true }, markdown: { type: "boolean" } } });
  const [action, ...targets] = positionals;
  if (!ACTIONS.includes(action)) fail("usage", "unknown_action", ACTIONS.join(", "));
  if (action === "bench") return bench(v, io);
  if (v.repo && !(v.name && v.rev)) fail("usage", "name_and_rev_required");
  const input = v.backlog ? json(v.backlog) : null;
  const snapshot = input ? normalize(Array.isArray(input) ? fromConnector(input) : input).snapshot : null;
  const index = v.index ? readIndex(v.index) : null, facts = v.repo ? readRepository({ clone: v.repo, name: v.name, rev: v.rev, index }) : null;
  const show = (value, render) => { io.out(v.markdown && render ? render(value) : pretty(value)); return EXIT.ok; };
  if (action === "impact" || action === "history") {
    if (!facts) fail("usage", "repo_required");
    if (action === "history") return show({ commit: facts.commit, commits: facts.data.commits.length, gaps: facts.data.gaps, classes: Object.fromEntries([...Map.groupBy(facts.data.defects.flatMap((d) => d.classes), (c) => c)].sort().map(([c, l]) => [c, l.length])), hotspots: hotspots(facts) });
    if (!targets.length) fail("usage", "target_required");
    return show({ commit: facts.commit, impact: reach(facts, targets.flatMap((t) => facts.under(t))) ?? fail("abstained", "code_index_not_supplied") });
  }
  if (action === "spec" && !snapshot && !v.title) fail("usage", "backlog_or_title_required");
  if (action !== "spec" && !snapshot) fail("usage", "backlog_required");
  if (action === "related") return show(relatedIssues(snapshot, whole(v.issue ?? "", "issue_required"), { facts, ...(v.limit ? { limit: whole(v.limit, "bad_limit") } : {}) }));
  const references = (v.reference ?? []).map((x) => { const m = /^([\w.-]+\/[\w.-]+)=(.+)@([^@]+)$/.exec(x) ?? fail("usage", "bad_reference"); return readRepository({ name: m[1], clone: m[2], rev: m[3] }); });
  const reconciled = snapshot ? reconcile(snapshot, facts, { references, ownership: v.ownership ? checkOwnership(json(v.ownership)) : null, ...(v.at ? { at: v.at } : {}) }) : null;
  if (action === "records") return show(Object.fromEntries(Object.entries(catalog(snapshot, facts)).map(([k, c]) => [k, { known: c.known, reason: c.reason, count: c.known ? c.records.length : null, ...(targets.includes(k) ? { records: c.records } : {}) }])));
  if (action === "report") return show(reconciled, renderReport);
  if (action === "changes") return show(proposeChanges(snapshot, reconciled.report), renderChanges);
  if (action === "schedule") { const b = backlogItems(snapshot); return show(schedule(b.items, { external: b.external, max_writers: v.writers ? whole(v.writers, "bad_writers") : 3, context: { backlog: reconciled.report.inputs.backlog, revision: facts?.commit ?? "none" } }), renderPlan); }
  const built = buildSpec({ ...(v.title ? { title: v.title } : {}), ...(v.kind ? { kind: v.kind } : {}), ...(v.issue ? { issue: whole(v.issue, "bad_issue") } : {}), targets }, { snapshot, facts, report: reconciled?.report ?? null });
  const problems = specProblems(built.spec, { snapshot, facts });
  if (problems.length) fail("internal", "specification_not_valid", problems.slice(0, 5).join(", "));
  return show(built, renderSpec);
}

/** Runs in a temporary directory with synthetic records. Times depend on the machine. The other values do not. */
function bench(v, io) {
  const seed = v.seed ? whole(v.seed, "bad_seed") : 1, total = v.records ? whole(v.records, "bad_records") : 1640;
  if (total < 100 || total > 20000) fail("usage", "bad_records", "100 to 20000");
  const pulls = Math.round(total * 0.39), dir = mkdtempSync(path.join(tmpdir(), "dsi-plan-"));
  try {
    const generated = generate({ seed, issues: total - pulls, pulls }), built = buildRepository(dir, generated), input = generated.input(built.shas), ms = {};
    const time = (k, f) => { const t = performance.now(), r = f(); ms[k] = Math.round(performance.now() - t); return r; };
    const facts = time("read_repository", () => readRepository({ clone: dir, name: REPO, rev: built.head, history_limit: 20000 }));
    const snapshot = time("normalize", () => normalize(input).snapshot);
    time("reconcile", () => reconcile(snapshot, facts));
    const b = backlogItems(snapshot); time("schedule", () => schedule(b.items, { external: b.external }));
    const peak = Math.round(process.resourceUsage().maxRSS / 1024);
    io.out(pretty({ seed, ...evaluate({ generated, input, facts }), milliseconds: ms, peak_memory_mib: peak }));
  } finally { rmSync(dir, { recursive: true, force: true }); }
  return EXIT.ok;
}
