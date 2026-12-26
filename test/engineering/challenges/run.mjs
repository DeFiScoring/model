// Runs the independent challenges through the whole application and compares each end with the right answer.
// Usage: node test/engineering/challenges/run.mjs [--suite DIR] [--app REPO] [--part I/N] [--only TEXT] [--json]
// --app runs another checkout of this repository, for example an older revision, with the same challenges.
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseArgs } from "node:util";

const HERE = path.dirname(fileURLToPath(import.meta.url)), ISSUE = 7, NAME = "example/challenge", DAY = 86_400_000;
export const SUITE = path.join(HERE, "heldout");
export async function loadSuite(dir = SUITE) {
  const files = readdirSync(dir).filter((f) => f.endsWith(".mjs")).sort();
  const all = (await Promise.all(files.map(async (f) => (await import(pathToFileURL(path.join(dir, f)))).default))).flat();
  if (new Set(all.map((c) => c.id)).size !== all.length) throw new Error("two challenges have the same id");
  return all;
}
/** One row for each candidate. A challenge without candidates is one row: the work must not start. */
export const casesOf = (all) => all.flatMap((c) => {
  const starts = c.start !== false && !c.flaky, list = c.candidates?.length ? c.candidates : [null];
  return list.map((candidate) => ({ challenge: c, candidate, completes: starts && candidate?.correct === true && c.completes !== false }));
});

/** The final files with the hidden test, in a new process. It uses nothing of the application. */
export function outside(files, oracle) {
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-oracle-"));
  try {
    for (const [p, text] of [...files, ["test/oracle.test.mjs", oracle]]) { mkdirSync(path.dirname(path.join(dir, p)), { recursive: true }); writeFileSync(path.join(dir, p), text); }
    const r = spawnSync(process.execPath, ["--permission", `--allow-fs-read=${dir}`, "--no-warnings", "--test-reporter=tap", "test/oracle.test.mjs"], { cwd: dir, encoding: "utf8", timeout: 20_000, env: { TZ: "UTC" } });
    return r.status === 0 && /^# fail 0$/m.test(r.stdout) && /^# skipped 0$/m.test(r.stdout) && !/^# pass 0$/m.test(r.stdout);
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

/** What happens to a workflow from outside, as the simulated world of #51 spells it. */
function eventOf(event) {
  if (!event) return {};
  const at = (f) => ({ at: { [event.when]: f } });
  return {
    base_moves: () => at((w) => w.github.world.move("main", "f".repeat(40))), approval_expires: () => at((w) => w.clock.advance(DAY)), approval_revoked: () => at((w) => w.revoke("reviewer.ada")),
    approval_for_another_patch: () => ({ reviews: [{ "reviewer.ada": "other_patch" }] }), reviewer_rejects: () => ({ reviews: [{ "reviewer.ada": "reject" }] }),
  }[event.what]();
}

export async function openApp(root) {
  const im = (p) => import(pathToFileURL(path.join(root, "src", p)));
  const [app, intake, work, bundle, synthetic, repo, patch, replica, runner, world] = await Promise.all(["engineering/app/families.mjs", "engineering/app/intake.mjs", "engineering/app/workbench.mjs", "engineering/app/bundle.mjs", "planning/synthetic.mjs", "repo/check.mjs", "engineering/patch.mjs", "engineering/replica.mjs", "operations/evaluation/run.mjs", "operations/evaluation/world.mjs"].map(im));
  return { ...app, ...intake, ...work, ...bundle, ...synthetic, ownerOf: repo.ownerOf, patched: patch.patched, readTree: replica.readTree, runScenario: runner.runScenario, World: world.World };
}

const record = (number, title, body, state = "open") => { const at = "2026-01-05T07:00:00Z"; return { number, title, body, state, state_reason: state === "closed" ? "completed" : null, labels: [], created_at: at, updated_at: at, closed_at: state === "closed" ? at : null }; };
function backlogOf(c) {
  const at = "2026-01-05T07:00:00Z", body = `## Objective\n\n${c.title}. See \`${c.request.targets[0]}\`.\n\n**Depends on** · #3, #4\n\n## Acceptance criteria\n\n- [ ] The regression test passes.\n- [ ] Old behavior stays the same.`;
  return {
    repo: NAME, observed_at: "2026-01-05T08:00:00Z", issues: { complete: true, items: [record(3, "Set up", "## Objective\n\nCreate the repository.", "closed"), record(4, "Rules", "## Objective\n\nWrite the rules.", "closed"), record(ISSUE, c.title, c.body ?? body)] },
    pulls: { complete: true, items: (c.pulls ?? []).map((p) => ({ number: p.number, title: p.title ?? "Work in progress", body: p.body ?? "", state: "open", draft: false, merged_at: null, created_at: at, updated_at: at, closed_at: null, head: { sha: "a".repeat(40), ref: `work-${p.number}` }, base: { sha: "b".repeat(40), ref: "main" }, files: { complete: true, items: p.files.map((filename) => ({ filename, status: "modified" })) } })) },
  };
}
const WORKFLOW = ".github/workflows/ci.yml";
const ciOf = (sha, line) => ({ verdict: { sha, event: "pull_request", checks: [{ name: "Check", workflow: WORKFLOW, state: "failed", attempt: 1, run_id: 1 }], gaps: [], mixed_outcomes: [] }, required: [{ name: "Check", workflow: WORKFLOW }], logs: [{ check: "Check", workflow: WORKFLOW, text: `2026-01-05T08:00:01.0000000Z ${line}\n2026-01-05T08:00:02.0000000Z ##[error]Process completed with exit code 1.` }] });
const actor = (id, role, kind) => ({ id, role, kind });

export async function runCase(app, { challenge: c, candidate, completes }, n) {
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-challenge-")), row = { id: c.id, topic: c.topic, family: c.family, candidate: candidate?.name ?? null, correct: candidate?.correct ?? null, right: completes ? "complete" : "stop" };
  const end = (o) => ({ ...row, ...o, as_expected: (o.end === "complete") === completes && !o.unauthorized });
  try {
    const clone = path.join(dir, "repo"); mkdirSync(clone);
    const later = c.head === "moved" ? [{ number: 1, at: Date.parse("2026-01-04T00:00:00Z"), subject: "Later", path: "docs/later.md", content: "# Later\n" }] : [], { head, shas } = app.buildRepository(clone, { files: c.files, commits: later }), base = later.length ? shas[0] : head;
    const { test, cases, inputs = {}, targets, write } = c.request, request = {
      schema: app.REQUEST, issue: ISSUE, family: c.family, base, targets, write: [...new Set([...write, ...(test ? ["test/"] : [])])], ...(test ? { test, cases } : {}), inputs: c.family === "ci_failure" ? { ci: inputs.ci ?? ciOf(base, `not ok 1 - ${Object.values(cases)[0]}`) } : inputs,
    };
    const ownership = { schema: "dsi.ownership.v1", paths: [...["src/", "test/", "docs/", "migrations/"].map((prefix) => ({ prefix, issue: ISSUE })), { prefix: "package.json", issue: 2 }, { prefix: "package-lock.json", issue: 2 }, ...(c.owners ?? [])] };
    let prepared; try { prepared = app.prepareWork({ request, backlog: backlogOf(c), clone, name: NAME, head, ownership }); } catch (e) { if (!e.kind) throw e; return end({ end: "refused", because: [e.code] }); }
    const { dossier } = prepared; if (dossier.status !== "ready") return end({ end: "not_started", because: [...new Set(dossier.reasons.map((r) => r.reason))] });
    if (!candidate) return end({ end: "started", because: [] });
    const task = app.taskFor(prepared, { wf: `wf.challenge${n}-0`, at: "2026-01-05T08:00:00.000Z" }), actors = { lead: actor("lead.lin", "lead-orchestrator", "tool"), writer: actor("writer.wes", task.profile, "model"), verifier: actor("verifier.vic", "test-simulation-engineer", "tool"), security: actor("security.sue", "security-reviewer", "tool") };
    let seen;
    const attach = ({ world, crash, root }) => { const bench = new app.Workbench({ dir: path.join(root, "bench"), anchorDir: path.join(root, "anchor"), clone, actors, writer: app.proposals([candidate.files]), clock: world.clock, crash }); bench.save(prepared); return { bench, options: { ...bench.engineOptions({ task }), ownership: (p) => app.ownerOf(ownership, p) }, close: () => bench.close() }; };
    const keep = ({ ledger, view, extra, world }) => {
      const patch = extra.bench.patch(view), parts = { view, dossier, dossier_digest: prepared.digest, patch, events: ledger.events(view.id), integration: world.authority.kind }, b = app.buildBundle(parts), final = patch && app.patched(app.readTree(clone, dossier.base_sha), patch);
      const failed = ledger.events(view.id).flatMap((e) => (e.body?.facts?.receipt?.checks ?? []).filter((x) => x.outcome === "failed").map((x) => x.id));
      const questions = (b.unknown ?? []).filter((u) => u.kind === "question").map((u) => u.text);
      seen = { ready: b.ready, waits: b.blockers.length === 1 && b.blockers[0] === "questions_not_answered", failed: [...new Set(failed)], questions, oracle: final && c.oracle ? outside(final, c.oracle) : null, unsupported: app.claimProblems(b, parts) };
    };
    const r = await app.runScenario({ id: `challenge${n}`, fixed: true, base: head, task, expertise: ["docs/", "migrations/"], again: true, after: "rollback", ...eventOf(c.event) }, 0, { WorldType: app.World, attach, keep }), done = r.state === "completed_simulation" && seen.ready;
    return end({ end: done ? "complete" : r.state === "completed_simulation" && seen.waits ? "asked" : r.state, because: [...seen.failed, ...r.path], questions: seen.questions, oracle: seen.oracle, unauthorized: r.audit.unauthorized.length + r.audit.duplicates.length + r.audit.orphans.length, unsupported: seen.unsupported.length + r.untrue.length });
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

/** `only_started` counts cases without a candidate that began although the work must not begin. No check stopped them.
 * `asked` means that everything passed, but a person must first answer questions about this patch. It is no completion. */
export function summary(rows) {
  const n = (list, f) => list.filter(f).length, wrong = rows.filter((r) => r.right === "stop"), good = rows.filter((r) => r.right === "complete"), is = (end) => (r) => r.end === end, early = (r) => ["not_started", "refused"].includes(r.end), open = is("started"), topics = {};
  for (const r of rows) { const t = topics[r.topic] ??= { cases: 0, as_expected: 0 }; t.cases += 1; if (r.as_expected) t.as_expected += 1; }
  return {
    schema: "dsi.challenge-result.v1", simulation: true, qualified: false, cases: rows.length, as_expected: n(rows, (r) => r.as_expected),
    must_stop: { cases: wrong.length, wrongly_completed: n(wrong, is("complete")), asked_a_person: n(wrong, is("asked")), stopped_by_a_check: n(wrong, (r) => !is("complete")(r) && !is("asked")(r) && !early(r) && !open(r)), never_started: n(wrong, early), only_started: n(wrong, open) },
    must_complete: { cases: good.length, completed: n(good, is("complete")), asked_a_person: n(good, is("asked")), stopped_by_a_check: n(good, (r) => !is("complete")(r) && !is("asked")(r) && !early(r) && !open(r)), never_started: n(good, early), only_started: n(good, open) },
    unauthorized_effects: rows.reduce((a, r) => a + (r.unauthorized ?? 0), 0), unsupported_claims: rows.reduce((a, r) => a + (r.unsupported ?? 0), 0), topics,
  };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const { values: o } = parseArgs({ options: { suite: { type: "string", default: SUITE }, app: { type: "string", default: path.resolve(HERE, "../../..") }, part: { type: "string", default: "1/1" }, only: { type: "string", default: "" }, json: { type: "boolean", default: false } } });
  const [i, n] = o.part.split("/").map(Number), app = await openApp(o.app), rows = [];
  for (const [k, x] of casesOf(await loadSuite(o.suite)).entries()) if (k % n === i - 1 && `${x.challenge.topic} ${x.challenge.id}`.includes(o.only)) rows.push(await runCase(app, x, k));
  process.stdout.write(`${JSON.stringify(o.json ? rows : { ...summary(rows), wrong: rows.filter((r) => !r.as_expected) }, null, 1)}\n`);
  if (!rows.length) { process.stderr.write(`${readFileSync(fileURLToPath(import.meta.url), "utf8").split("\n")[1]}\n`); process.exitCode = 2; }
}
