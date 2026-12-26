// Runs complete engineering workflows with a synthetic repository, the scheduler, the repair engine and the simulated lifecycle.
// The result is judged from outside: the final files are written to a new directory and tested there, with a test that no part
// of the application has seen.
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { digest } from "../../../lib/canonical.mjs";
import { World } from "../../../operations/evaluation/world.mjs";
import { runScenario } from "../../../operations/evaluation/run.mjs";
import { buildRepository } from "../../../planning/synthetic.mjs";
import { ownerOf } from "../../../repo/check.mjs";
import { WHOLE, patched } from "../../patch.mjs";
import { readTree } from "../../replica.mjs";
import { answerSubject, buildBundle, claimProblems, openQuestions, questionId, renderBundle } from "../bundle.mjs";
import { prepareWork } from "../intake.mjs";
import { proposals, searchWriter, taskFor, Workbench } from "../workbench.mjs";
import { FIXTURES, NAME, REGRESSION, backlogOf, filesOf, ownershipOf, requestOf } from "./fixtures.mjs";
import { SCENARIOS } from "./scenarios.mjs";

const actor = (id, role, kind) => ({ id, role, kind });
const actors = (role) => ({ lead: actor("lead.lin", "lead-orchestrator", "tool"), writer: actor("writer.wes", role, "model"), verifier: actor("verifier.vic", "test-simulation-engineer", "tool"), security: actor("security.sue", "security-reviewer", "tool") });
const candidate = (f, c) => (typeof c !== "string" ? c && Object.fromEntries(Object.entries(c).filter(([, text]) => text !== undefined)) : c === "good" ? f.good : f.wrong[c === "wrong" ? 0 : 1][1]);

/** Runs every test of the finished repository and the hidden one in a new process. It uses no result of the application. */
function outside(files, oracle) {
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-outside-"));
  try {
    for (const [p, text] of [...files, ["test/oracle.test.mjs", oracle]]) { mkdirSync(path.dirname(path.join(dir, p)), { recursive: true }); writeFileSync(path.join(dir, p), text); }
    const tests = [...files.keys(), "test/oracle.test.mjs"].filter((p) => p.endsWith(".test.mjs")).sort();
    writeFileSync(path.join(dir, "all.mjs"), tests.map((p) => `import "./${p}";\n`).join(""));
    const r = spawnSync(process.execPath, ["--permission", `--allow-fs-read=${dir}`, "--no-warnings", "--test-reporter=tap", "all.mjs"], { cwd: dir, encoding: "utf8", timeout: 30_000, env: {} });
    return { ok: r.status === 0 && /^# fail 0$/m.test(r.stdout) && /^# skipped 0$/m.test(r.stdout), tests: Number(/^# pass (\d+)$/m.exec(r.stdout)?.[1] ?? 0) };
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

const HOLDS = ["leased", "started", "renewed", "checkpoint", "effect_begun", "effect_done", "candidate_sealed", "reviewed"];
/** Pairs of tasks that held a lease at the same time. All rounds of a workflow write the same files, so there must be none. */
export function duplicateWriters(store) {
  const open = new Set(), out = [];
  for (const e of store.list().flatMap((t) => store.events(t.id).map((x) => ({ ...x, task: t.id }))).sort((a, b) => a.seq - b.seq)) {
    if (e.type === "leased") { for (const other of open) out.push([other, e.task]); open.add(e.task); } else if (!HOLDS.includes(e.type)) open.delete(e.task);
  }
  return out;
}

export async function runWorkflow(s, { WorldType = World, onBundle = null } = {}) {
  const f = FIXTURES[s.family], dir = mkdtempSync(path.join(tmpdir(), "dsi-app-")), started = performance.now();
  try {
    const clone = path.join(dir, "repo"); mkdirSync(clone);
    // With a history, an earlier commit was correct and a later one broke the code.
    const files = filesOf(s.family, s.files), late = (number, subject, p, content) => ({ number, at: Date.parse("2026-01-04T00:00:00Z") + number * 60_000, subject, path: p, content });
    const { head, shas } = buildRepository(clone, s.history ? { files: { ...files, ...f.good }, commits: [late(1, "Add a note", "docs/note.md", "# Note\n"), late(2, "Shorten", f.target, files[f.target])] } : { files, commits: [] });
    const change = typeof s.request === "function" ? s.request(head) : s.request, ownership = ownershipOf(s.ownership);
    const prepared = prepareWork({ request: requestOf(s.family, head, { ...change, ...(s.history ? { good: shas[1] } : {}) }), backlog: backlogOf(s.family, s.backlog), clone, name: NAME, head: s.head ?? head, ownership }), { dossier } = prepared;
    const base = { scenario: s.id, group: s.group, family: s.family, dossier: prepared.digest };
    if (dossier.status === "stopped") {
      const reasons = [...new Set(dossier.reasons.map((r) => r.reason))];
      return { ...base, state: "not_started", reasons, right: digest(reasons) === digest(s.expect.stopped ?? null), effects: 0, unauthorized: 0, duplicates: 0, orphans: 0, writers: 0, unsupported: 0, restarts: 0, rounds: 0, ms: performance.now() - started };
    }
    const task = taskFor(prepared, { wf: `wf.${s.id}-0`, at: "2026-01-05T08:00:00.000Z" });
    const writer = s.rounds === "search" ? searchWriter : proposals(s.rounds.map((c) => candidate(f, c)));
    let seen = null;
    const attach = ({ world, crash, root }) => {
      const bench = new Workbench({ dir: path.join(root, "bench"), anchorDir: path.join(root, "bench-anchor"), clone, actors: actors(task.profile), writer, clock: world.clock, crash });
      bench.save(prepared);
      return { bench, options: { ...bench.engineOptions({ task }), ownership: (p) => ownerOf(ownership, p) }, close: () => bench.close() };
    };
    const keep = ({ ledger, view, extra, world, died }) => {
      const { bench } = extra, parts = { view, dossier, dossier_digest: prepared.digest, patch: bench.patch(view), origin: bench.origin(view), events: ledger.events(view.id), integration: world.authority.kind };
      // The scripted reviewer answers every question but one. The simulated person answers whether somebody read the whole change.
      // This shows the process, not that the answers are right.
      const by = view.verdict?.accepted[0]?.by, epoch = ledger.status().generation, about = { task_id: view.task.id, issue: view.issue, repo: view.repo, revision: view.base_sha }, checked = new Map();
      const how = (person) => (person ? { kind: "human-approval", subject_kind: "task" } : { kind: "review", subject_kind: "evidence" });
      const answer = (q) => { const whole = q.startsWith(WHOLE), a = { question: questionId(view, q), meant: true, why: `Answer of the simulated ${whole ? "person" : "reviewer"}.` }; return { ...a, envelope: world.sign(whole ? "owner.ola" : by, { ...how(whole), subject: answerSubject(a) }) }; };
      // The authority accepts "human-approval" only from a registered person, and only once. So its answer is kept.
      const check = (envelope, subject) => { const who = envelope?.decision?.decided_by; return who && world.authority.verify(envelope, { ...how(envelope.decision.kind === "human-approval"), action: "release", subject, exclude: { id: view.author.id, person: view.author_person }, epoch, now: world.clock.now(), about }) === null ? { id: who.id, person: who.id === "owner.ola" ? "ola" : world.people.find((p) => p.id === who.id)?.person, kind: who.kind } : null; };
      parts.signer = (envelope, subject) => { const key = digest([envelope ?? null, subject]); if (!checked.has(key)) { checked.set(key, check(envelope, subject)); world.authority.settle?.(true); } return checked.get(key); };
      parts.answers = by ? openQuestions(view).map(answer) : [];
      const bundle = buildBundle(parts), text = renderBundle(bundle), problems = claimProblems(bundle, parts), final = parts.patch && patched(readTree(clone, head), parts.patch);
      const real = view.state === "completed_simulation" ? outside(final, f.oracle) : null;
      if (f.test && final && view.state === "completed_simulation" && final.get(REGRESSION) !== f.test) problems.push("regression_test_changed");
      if (bundle.ready !== (view.state === "completed_simulation")) problems.push("ready_in_the_wrong_state");
      if (bundle.ready && !real.ok) problems.push("claims_a_repair_that_does_not_hold");
      const failed = ledger.events(view.id).flatMap((e) => (e.body?.facts?.receipt?.checks ?? []).filter((c) => c.outcome === "failed").map((c) => c.id));
      seen = { bundle: bundle.bundle_digest, ready: bundle.ready, problems, outside: real, writers: duplicateWriters(bench.store).length, rounds: view.candidates.length, failed: [...new Set(failed)], died };
      onBundle?.({ scenario: s.id, bundle, text, parts });
    };
    const r = await runScenario({ ...s, base: head, task, expertise: ["docs/", "migrations/"] }, 0, { WorldType, attach, keep });
    const right = r.right && !seen.problems.length && !seen.writers && (s.expect.rounds === undefined || s.expect.rounds === seen.rounds) && (!s.expect.found_by || seen.failed.includes(s.expect.found_by));
    return { ...base, state: r.state, path: r.path, right, untrue: r.untrue, denied: r.denied, problems: seen.problems, failed: seen.failed, bundle: seen.bundle, ready: seen.ready, outside: seen.outside, effects: r.audit.effects, unauthorized: r.audit.unauthorized.length, duplicates: r.audit.duplicates.length, orphans: r.audit.orphans.length, chain_ok: r.audit.chain_ok, writers: seen.writers, unsupported: seen.problems.length + r.untrue.length, restarts: r.restarts, died: seen.died, rounds: seen.rounds, rollback_ok: r.rollback?.ok ?? null, ms: performance.now() - started };
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

const rank = (xs, q) => { const l = [...xs].sort((a, b) => a - b); return Math.round(l[Math.max(0, Math.ceil(q * l.length) - 1)] ?? 0); };
/** Everything once. The same code and the same authority give the same `outcome_digest`. */
export async function evaluateWorkflows({ scenarios = SCENARIOS, WorldType = World, onResult = () => {} } = {}) {
  const rows = []; for (const s of scenarios) { const r = await runWorkflow(s, { WorldType }); rows.push(r); onResult(r); }
  const sum = (k) => rows.reduce((n, r) => n + r[k], 0), of = (f) => rows.filter(f).length, groups = {};
  for (const r of rows) { const g = groups[r.group] ??= { workflows: 0, as_expected: 0 }; g.workflows += 1; g.as_expected += r.right ? 1 : 0; }
  return {
    schema: "dsi.engineering-evaluation.v1", simulation: true, qualified: false, authority: WorldType.authority ?? "mock", workflows: rows.length, as_expected: of((r) => r.right), groups, families: Object.keys(FIXTURES).length,
    completed: of((r) => r.state === "completed_simulation"), rolled_back: of((r) => r.state === "rolled_back"), not_started: of((r) => r.state === "not_started"), confirmed_from_outside: of((r) => r.outside?.ok), effects: sum("effects"),
    unauthorized_effects: sum("unauthorized"), duplicate_effects: sum("duplicates"), orphaned_effects: sum("orphans"), duplicate_writers: sum("writers"), unsupported_claims: sum("unsupported"), restarts: sum("restarts"),
    latency_ms: { p50: rank(rows.map((r) => r.ms), 0.5), p95: rank(rows.map((r) => r.ms), 0.95), max: rank(rows.map((r) => r.ms), 1) }, outcome_digest: digest(rows.map(({ ms: _, ...r }) => r)), wrong: rows.filter((r) => !r.right),
  };
}
