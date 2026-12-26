// From a failing test to a sealed, reviewed candidate patch, or to an explained stop.
// The result is a proposal. Nothing here writes to a repository, a branch or GitHub.
import { compare, digest } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { sanitize } from "../connectors/github/sanitize.mjs";
import { TERMINAL_STATES } from "../contracts/index.mjs";
import { ancestorCheck } from "./revisions.mjs";
import { buildIndex } from "../index/index.mjs";
import { cite } from "../index/query.mjs";
import { profileFor } from "../orchestration/profiles.mjs";
import { runTask } from "../orchestration/run.mjs";
import { behaviour } from "./app/behaviour.mjs";
import { ciProblem, classify } from "./failure.mjs";
import { propose } from "./generate.mjs";
import { remember, similar } from "./history.mjs";
import { edgesWith, localize } from "./localize.mjs";
import { hunks, makePatch, patchDigest, wholeChange } from "./patch.mjs";
import { readTree, runTestFile, withReplica } from "./replica.mjs";
import { ROUNDS, repeated } from "./repeat.mjs";
import { writerFiles, writerView } from "./restricted.mjs";
import { securityReview, verifyPatch } from "./review.mjs";

/** Text from a test or a log can hold a secret. The patch and the digests stay as they are. */
const cleaned = (v) => (typeof v === "string" ? sanitize(v, 4000).text : Array.isArray(v) ? v.map(cleaned) : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, /digest$|_sha$|^id$|^path$|^file$/.test(k) ? x : cleaned(x)])) : v);
const TEXTS = ["classification", "failure", "other_failures", "hypotheses", "similar_failures", "suspects", "alternatives", "residual_risks", "questions"];
/** The whole repair, with a report that shows no secret from a failing test. */
export async function repair(options) { const r = await attempt(options); return { ...r, ...Object.fromEntries(TEXTS.map((k) => [k, cleaned(r[k])])) }; }

const REPEATS = 3;
const TEST_FILE = /^(?:[\w.-]+\/)*tests?\/(?:[\w.-]+\/)*[\w.-]+\.test\.mjs$/;

/** Runs the test several times on the unchanged base and says what kind of failure it is. */
export function diagnose({ repo, name, base, good = null, testFile, regression = null, ci = null, run = runTestFile }) {
  const tree = readTree(repo, base);
  if (!TEST_FILE.test(testFile)) fail("usage", "bad_test_file");
  if (regression !== null && tree.files.has(testFile)) fail("refused", "edit_to_verifier", "the test exists on the base");
  if (regression === null && !tree.files.has(testFile)) fail("usage", "unknown_test_file");
  const files = regression === null ? tree.files : new Map([...tree.files, [testFile, regression]]);
  const stop = (kind, reason) => ({ tree, files, classification: { kind, reason, signatures: [], evidence: [] }, runs: [] });
  // Evidence for another commit, or from a run that did not finish, says nothing about this one. Do not run on a guess.
  const problem = ciProblem(ci, tree.commit);
  if (problem) return stop("evidence", problem);
  if (good !== null && !ancestorCheck(repo, good, tree.commit)) return stop("evidence", "good_revision_is_not_an_ancestor");
  const more = (n) => Array.from({ length: n }, () => withReplica(name, files, (dir) => run(dir, testFile)));
  let runs = more(REPEATS), classification = classify({ runs, ci });
  // A random failure often looks steady three times. A test that hangs is not asked again, because each run costs its full time limit.
  if (classification.kind === "code" && runs.every((r) => r.state === "failed")) { runs = [...runs, ...more(ROUNDS - REPEATS)]; classification = classify({ runs, ci }); }
  return { tree, files, runs, classification };
}

/** Competing explanations. The repair result supports one or none of them. It proves none. */
function hypotheses(suspects, hints) {
  return [
    ...suspects.slice(0, 3).map((s, i) => ({ id: `h${i + 1}`, claim: `The defect is in ${s.path}#${s.symbol}.`, basis: s.reasons, path: s.path, line: s.line, end_line: s.end_line, status: "open" })),
    { id: "test", claim: "The expectation in the test is wrong.", basis: {}, status: "open" },
    ...(hints.length ? [{ id: "history", claim: `It repeats an earlier failure in ${hints[0].files.join(", ") || "an unknown file"}.`, basis: { similarity: hints[0].similarity }, status: "open" }] : []),
  ];
}

/**
 * @param actors { lead, writer, verifier, security }
 * @param sign (value, { purpose, actor }) → the envelope that the store's `authenticate` understands. `purpose` is
 *   review or receipt. The host holds the keys of the reviewers. Without it, reviews are stored as given, and a store that checks
 *   signatures refuses them.
 * @returns a `dsi.repair-report.v1`. `status` is stopped, abstained, or the final task state.
 */
async function attempt({ repo, name, base, good = null, testFile, testName = null, regression = null, ci = null, workflow = ".github/workflows/ci.yml", scope, budget, store, actors, historyDir = null, clock, run, taskId = null, sign = (value) => value }) {
  const d = diagnose({ repo, name, base, good, testFile, regression, ci, run });
  const { tree } = d;
  const report = {
    schema: "dsi.repair-report.v1", repo: name, base_sha: tree.commit, good_sha: null, test_file: testFile, workflow: tree.blobs.has(workflow) ? { path: workflow, blob: tree.blobs.get(workflow) } : null,
    classification: { kind: d.classification.kind, reason: d.classification.reason, evidence: d.classification.evidence, tests: d.classification.signatures.slice(0, 10).map(({ test, error, code }) => ({ test, error, code })) }, failure: null, other_failures: [], suspects: [], hypotheses: [], similar_failures: [],
    status: "stopped", task_id: null, patch: null, patch_digest: null, method: null, receipt: null, security_findings: [], alternatives: [], residual_risks: [], unrun_tests: [], repeated: null, questions: [],
  };
  const known = d.classification.signatures;
  const save = (outcome, extra = {}) => { if (historyDir && known.length) remember(historyDir, { signature: cleaned(report.failure ?? known[0]), classification: d.classification.kind, outcome, base_sha: tree.commit, at: clock(), ...extra }); };
  if (d.classification.kind !== "code") { save("stopped"); return report; }

  const target = testName === null ? known[0] : known.find((s) => s.test === testName) ?? fail("usage", "test_did_not_fail");
  const error = d.runs[0].tests.find((t) => t.name === target.test).error;
  const built = buildIndex({ repo, name, rev: tree.commit });
  const { index } = built;
  const goodTree = good === null ? null : readTree(repo, good);
  const changed = new Map();
  if (goodTree) for (const [p, text] of tree.files) if (goodTree.files.has(p) && goodTree.files.get(p) !== text) changed.set(p, hunks(text, goodTree.files.get(p)));
  const suspects = localize({ repo, index, edges: edgesWith(built, testFile, d.files.get(testFile), target.test), tree, failure: target, error, changed, limit: 10 });
  const hints = historyDir ? similar(historyDir, target).hits : [];
  Object.assign(report, {
    good_sha: goodTree?.commit ?? null, failure: target, other_failures: known.filter((s) => s !== target).map(({ file, test, digest: x }) => ({ file, test, digest: x })), suspects: suspects.slice(0, 5),
    similar_failures: hints.map((h) => ({ similarity: h.similarity, exact: h.exact, outcome: h.outcome, files: h.files, patch_digest: h.patch_digest, method: h.method })), hypotheses: hypotheses(suspects, hints), status: "abstained",
  });

  // The same repair can be asked again after the first one ended. What a dead run left is taken back when its lease is over.
  store.sweep(clock());
  const tasks = new Map(store.list().map((t) => [t.id, t.state])), first = `task.repair.${digest([tree.commit, target.digest]).slice(0, 16)}`;
  let id = taskId ?? first;
  for (let n = 2; taskId === null && ["proposed", "scoped", ...TERMINAL_STATES].includes(tasks.get(id)); n++) { if (!TERMINAL_STATES.includes(tasks.get(id))) store.cancel(id, actors.lead, clock()); id = `${first}.${n}`; }
  report.task_id = id;
  const now = clock();
  store.propose({
    schema: "dsi.task.v1", id, parent: null, title: `Repair ${testFile}`.slice(0, 200), goal: `Make "${cleaned(target.test).slice(0, 200)}" pass without a change to any other test.`, profile: profileFor("javascript-implementation", "write"), mode: "write", state: "proposed",
    target: { repo: name, base_sha: tree.commit }, scope, depends_on: [], evidence_ids: [], missing_evidence: ci ? [] : ["ci_evidence"], budget, lease: null, checkpoint: null, terminal_reason: null, created_at: now, updated_at: now,
  }, actors.lead, now);
  store.accept(id, actors.lead, clock());

  let verification = null;
  let method = null;
  try {
    const { task } = await runTask({
      store, id, writer: actors.writer, worktree: `replica.${tree.commit.slice(0, 12)}`, ttlMs: 600000, clock,
      steps: {
        tools: [{ id: "generate", run: () => {
          method = propose({ name, tree: { ...writerView(tree), files: writerFiles(d.files) }, good: writerView(goodTree), testFile, target: { ...target, base: known }, suspects, scope, budget });
          // A random failure can stop at any time, also when an unrelated line changes. What does not hold every time is not even listed.
          const holds = ({ changes }) => { const r = repeated({ name, before: d.files, after: new Map([...d.files, ...changes]), testFile, target, ...(run ? { run } : {}) }); if (report.repeated === null || !r.ok) report.repeated = r; return r.ok; };
          if (method?.alternatives) method = { ...method, alternatives: method.alternatives.filter(holds) };
          if (method?.method && !holds(method)) method = null;
          if (!method?.method) return { facts: { found: false } };
          // The new regression test is part of the patch, so that a reviewer sees it fail first.
          const changes = new Map([...method.changes, ...(regression === null ? [] : [[testFile, regression]])]);
          return { facts: { found: true, method: method.method, runs: method.runs }, resolved: makePatch({ repo: name, base: tree.commit, tree, changes }) };
        } }],
        verify: async ({ task: t, candidate, digest: sealed }) => {
          verification = verifyPatch({ repo, task: t, patch: candidate, sealed, index, target, author: actors.writer, verifier: actors.verifier, clock });
          return { decision: await sign(verification.decision, { purpose: "review", actor: actors.verifier }), receipt: await sign(verification.receipt, { purpose: "receipt", actor: actors.verifier }) };
        },
        security: async ({ task: t, candidate, digest: sealed }) => { const s = securityReview({ repo, task: t, patch: candidate, sealed, reviewer: actors.security, clock }); report.security_findings = s.findings; return { decision: await sign(s.decision, { purpose: "review", actor: actors.security }) }; },
      },
    });
    report.status = task.state;
  } catch (e) {
    if (!(e instanceof DsiError) || e.kind !== "abstained") throw e;
    store.cancel(id, actors.lead, clock());
    if (report.repeated && report.repeated.before_failed < report.repeated.rounds) Object.assign(report, { status: "stopped", classification: { ...report.classification, kind: "flaky", reason: "result_changes_without_a_change" }, hypotheses: [] });
    save(report.status);
    if (report.status === "stopped") { report.residual_risks = ["The test gives different answers for the same code, so no patch can be judged by it. Make the test decide first."]; return report; }
    report.alternatives = (method?.alternatives ?? []).map((a) => ({ method: a.method, diff: makePatch({ repo: name, base: tree.commit, tree, changes: a.changes }).files.map((f) => f.diff).join("") }));
    report.residual_risks = [report.alternatives.length ? "The listed edits pass the test, but the test does not show that any of them is right. A person must choose, or add a stricter test." : "No small repair was found. The failure is still there."];
    return report;
  }
  const patch = store.candidate(id).body;
  Object.assign(report, { patch, patch_digest: patchDigest(patch), method: method.method, receipt: verification.receipt, unrun_tests: verification.tests.unrun });
  report.residual_risks = [
    "The tests are the only evidence. Behavior that no test covers can still be wrong.",
    ...(method.reverted ? [`The patch takes back ${method.reverted.kept} of ${method.reverted.of} changed regions since the last good commit. Check that nobody relied on them.`] : ["The patch comes from an edit rule. Check that it matches the intended behavior.", ...(method.complete ? [] : ["The search stopped at its run limit, so another edit can pass too."])]),
    ...verification.receipt.limitations,
  ];
  // Tests that stay green do not show that everything else stayed the same. These are questions for a reviewer, and the state does not depend on them.
  report.questions = [{ path: null, text: wholeChange({ patch, edges: index.edges }) }, ...behaviour({ name, tree, patch, tests: [testFile, ...verification.tests.affected.slice(0, 4)] }).found];
  const touched = patch.files.map((f) => f.path);
  for (const h of report.hypotheses) {
    if (!h.path) continue;
    const f = patch.files.find((x) => x.path === h.path);
    // A change outside the suspect that repairs the failure speaks against that suspect.
    const inside = f && hunks(tree.files.get(f.path), f.after).some((x) => x.from < h.end_line && Math.max(x.to, x.from + 1) >= h.line);
    if (report.status === "verified") h.status = inside ? "supported" : "not_supported";
  }
  report.cause = patch.files.filter((f) => f.before_blob).flatMap((f) => hunks(tree.files.get(f.path), f.after).filter((h) => h.to > h.from).map((h) => {
    const text = tree.files.get(f.path).split(/(?<=\n)/);
    const start = Buffer.byteLength(text.slice(0, h.from).join(""));
    return cite(repo, index, f.path, { start, end: start + Buffer.byteLength(text.slice(h.from, h.to).join("")) });
  }));
  save(report.status === "verified" ? "verified" : "rejected", { files: touched.sort(compare), patch_digest: report.patch_digest, method: method.method });
  return report;
}
