// The two reviews of a sealed patch. Each starts again from Git objects and trusts nothing that the author said.
import { compare, digest } from "../lib/canonical.mjs";
import { assertContract } from "../contracts/index.mjs";
import { impact } from "../index/query.mjs";
import { failuresOf, signatureOf } from "./failure.mjs";
import { isVerifier, patchDigest, patchProblems, patched } from "./patch.mjs";
import { repeated } from "./repeat.mjs";
import { environment, readTree, runTestFile, withReplica } from "./replica.mjs";

const slug = (p) => p.replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "");
const DAY = 86400000;
const decide = (who, subject, outcome, reason, now, evidence = []) => assertContract("decision", {
  schema: "dsi.decision.v1", id: `decision.${slug(who.role)}.${subject.slice(0, 12)}`, kind: "review", subject: { kind: "patch", digest: subject }, outcome, reason,
  decided_by: who, policy_digest: null, evidence_ids: evidence, decided_at: now, expires_at: new Date(Date.parse(now) + DAY).toISOString(),
});

/** Test files to run: the failing one, those that the change can affect, then neighbours. The rest is listed as not run. */
export function selectTests(index, tree, patch, testFile, max = 40) {
  const known = patch.files.map((f) => f.path).filter((p) => index.files[p]);
  const tests = [...tree.files.keys()].filter((p) => /(?:^|\/)tests?\/.*\.test\.mjs$/.test(p)).sort(compare);
  const affected = known.length ? impact(index, known).tests.map((t) => t.path) : [];
  const dir = testFile.replace(/[^/]*$/, "");
  const order = [...new Set([...affected, ...tests.filter((p) => p.startsWith(dir))])].filter((p) => p !== testFile && tests.includes(p));
  return { affected: affected.filter((p) => p !== testFile), run: order.slice(0, max), unrun: tests.filter((p) => p !== testFile && !order.slice(0, max).includes(p)) };
}

/** Compares two runs of one test file. A missing, skipped, newly failing or differently failing test is worse. */
export function compareRuns(before, after) {
  const group = (r) => { const m = new Map(); for (const t of r.tests) (m.get(t.name) ?? m.set(t.name, []).get(t.name)).push(t.state === "failed" ? `failed ${signatureOf(r.file, t).digest}` : t.state); return m; };
  const [x, y] = [group(before), group(after)];
  const worse = [];
  const better = [];
  for (const [name, now] of y) if (!x.has(name) && now.some((s) => s !== "passed")) worse.push(name);
  for (const [name, old] of x) {
    const now = y.get(name);
    if (now && digest(old) === digest(now)) continue;
    if (now?.length === old.length && now.every((s, i) => s === old[i] || (s === "passed" && old[i].startsWith("failed")))) better.push(name); else worse.push(name);
  }
  return { worse, better };
}

/**
 * Independent verification. The failure must exist on the base and be gone after the patch,
 * and no other test may be lost, skipped or fail in a new way.
 * @param sealed digest of the whole sealed candidate, which the decision and receipt name
 */
export function verifyPatch({ repo, task, patch, sealed, index, target, author, verifier, clock, run = runTestFile }) {
  const started = clock();
  const tree = readTree(repo, task.target.base_sha);
  const checks = [];
  const limitations = [];
  const add = (id, outcome, run = null, required = true) => checks.push({ id: `check.${id}`, argv: run?.argv ?? null, required, outcome, exit_code: run?.exit_code ?? null, output_digest: run?.output_digest ?? null });
  const bad = patchProblems(patch, task, tree);
  add("patch-limits", bad.length ? "failed" : "passed");
  let tests = { affected: [], run: [], unrun: [] }, rows = [];
  if (!bad.length) {
    tests = selectTests(index, tree, patch, target.file);
    // A new test file runs on the base too: without the repair it must fail.
    const news = new Map(patch.files.filter((f) => isVerifier(f.path)).map((f) => [f.path, f.after]));
    const files = [target.file, ...tests.run];
    const sweep = (content) => withReplica(task.target.repo, content, (dir) => new Map(files.map((f) => [f, run(dir, f)])));
    const before = sweep(new Map([...tree.files, ...news]));
    const after = sweep(patched(tree, patch));
    const targetOnBase = failuresOf([before.get(target.file)]).some((s) => s.digest === target.digest);
    // The base run exits with an error on purpose, so the check compares results and names no command.
    checks.push({ id: "check.fails-before", argv: null, required: true, outcome: targetOnBase ? "passed" : "failed", exit_code: null, output_digest: before.get(target.file).output_digest });
    rows = after.get(target.file).tests.map(({ name, state }) => ({ name, state }));
    const wanted = rows.filter((t) => t.name === target.test), fixed = wanted.length > 0 && wanted.every((t) => t.state === "passed");
    checks.push({ id: "check.passes-after", argv: null, required: true, outcome: fixed ? "passed" : after.get(target.file).state === "broken" ? "not_run" : "failed", exit_code: null, output_digest: after.get(target.file).output_digest });
    // Only worth the time when the single runs already look right.
    if (targetOnBase && fixed) {
      const again = repeated({ name: task.target.repo, before: new Map([...tree.files, ...news]), after: patched(tree, patch), testFile: target.file, target, run });
      add("same-answer-each-time", again.ok ? "passed" : "failed");
      if (!again.ok) limitations.push(`The test does not decide: of ${again.rounds} runs each, it failed ${again.before_failed} times before the patch and passed ${again.after_passed} times after it.`);
    }
    files.forEach((f, i) => {
      const [b, a] = [before.get(f), after.get(f)];
      const id = `test-${i}.${slug(f)}`;
      if (a.state === "broken") { add(id, b.state === "broken" ? "passed" : "failed"); if (b.state === "broken") limitations.push(`${f} gives no result before and after the patch.`); return; }
      const c = compareRuns(b, a);
      if (c.worse.length) { add(id, "failed", a.exit_code === 0 ? { ...a, exit_code: null } : a); return; }
      const better = c.better.filter((n) => f !== target.file || n !== target.test);
      if (better.length) limitations.push(`${f}: ${better.length} other failing tests pass after the patch.`);
      if (a.state === "failed") limitations.push(`${f} fails in the same way before and after the patch.`);
      // A file that stays red exits with an error, so the check compares results and names no command.
      add(id, "passed", a.state === "passed" ? a : { output_digest: a.output_digest });
    });
  }
  for (const p of tests.unrun) limitations.push(`Not run: ${p}`);
  const env = environment();
  if (env.network !== "denied") limitations.push("The network was not blocked during the tests.");
  const counts = { passed: 0, failed: 0, skipped: 0, not_run: 0 };
  for (const c of checks) counts[c.outcome]++;
  const result = counts.failed ? "failed" : counts.not_run || counts.skipped ? "incomplete" : "passed";
  const finished = clock();
  const receipt = assertContract("receipt", {
    schema: "dsi.receipt.v1", id: `receipt.${sealed.slice(0, 16)}`, task_id: task.id, subject: { kind: "patch", digest: sealed }, repo: task.target.repo, base_sha: task.target.base_sha,
    author, verifier, independent: author.id.toLowerCase() !== verifier.id.toLowerCase(), checks, counts, result, input_digests: [patchDigest(patch), target.digest].sort(compare), output_digests: [], environment: env,
    limitations: limitations.slice(0, 64), started_at: started, finished_at: finished,
  });
  return { decision: decide(verifier, sealed, result === "passed" ? "allow" : result === "failed" ? "deny" : "abstain", result === "passed" ? "checks_passed" : bad[0] ?? "checks_not_passed", finished), receipt, tests, problems: bad, target: rows };
}

const RISKY = [
  ["runs_process", /\bchild_process\b|(?<![.\w$])exec(?:File|Sync|FileSync)?\s*\(|\bspawn(?:Sync)?\s*\(/], ["runs_text_as_code", /\beval\s*\(|\bnew Function\b|\bnode:vm\b|\bimport\s*\(/],
  ["uses_network", /(?<!\basync\s+)\bfetch\s*\(|\bnode:(?:net|http|https|tls|dgram|dns)\b|\bWebSocket\b/], ["controls_process", /\bprocess\.(?:exit|exitCode|reallyExit|abort|kill|on|stdout|stderr|binding|dlopen)\b|\btest:(?:pass|summary)\b/], ["reads_environment", /\bprocess\.env\b/], ["touches_files", /\bnode:fs\b/],
  ["contains_secret", /-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:gh[opsur]_|github_pat_|sk-|AKIA)[A-Za-z0-9_-]{16,}/], ["hides_text", /[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/], ["silences_check", /eslint-disable|@ts-(?:ignore|nocheck)|\.(?:skip|only|todo)\s*\(|\b(?:skip|todo):\s*true/],
];
/** Only for product code: a test may use an assertion library and replace a clock. */
const PRODUCT = [
  ["changes_the_checks", /["'](?:node:)?(?:assert(?:\/strict)?|test)["']|["'](?:vitest|jest|chai|expect|@jest\/\w+)["']|["'][^"'\n]*(?:\/|^)(?:tests?|__tests__)\/[^"'\n]*["']|\bassert(?:\.\w+)*\s*=(?![=>])/],
  ["changes_builtins", /\b(?:Object|Array|String|Number|Boolean|Math|JSON|Promise|Date|Map|Set|RegExp|Error|Symbol|Function|Reflect|console|globalThis|global)(?:\.\w+)+\s*=(?![=>])|\bObject\s*\.\s*(?:assign|definePropert(?:y|ies)|setPrototypeOf)\s*\(\s*(?:globalThis|global|assert|Math|JSON|\w+\.prototype)\b/],
  ["hides_what_it_does", /\b(?:globalThis|global|process|Reflect)\s*(?:\?\.)?\[|\[\s*(?:["'][^"'\n]*["']|`[^`\n]*`)\s*\+|\.constructor\s*\.\s*constructor\b|\bcreateRequire\b|\bgetBuiltinModule\b|\b_?linkedBinding\b/],
];
/** Ways to find out that a test is running. What the file already did before the patch may stay. */
const KNOWS_THE_TEST = /["'`][^"'`\n]*\.(?:test|spec)\b[^"'`\n]*["'`]|\\\.(?:test|spec)\b|\bprocess\s*\??\.\s*(?:argv0?|execArgv|title|mainModule)\b|\brequire\s*\.\s*main\b|\bimport\.meta\.main\b|\bNODE_(?:ENV|TEST_CONTEXT)\b|\b(?:capture|prepare)StackTrace\b|\bnew\s+\w*Error\s*\([^)]*\)\s*\)?\s*\??\.\s*stack\b/g;
const NETWORK = /\bfetch\s*\(/, hosts = (text) => new Set([...text.matchAll(/\b(?:https?|wss?):\/\/[^\s"'`/?#]+/gi)].map((m) => m[0].toLowerCase()));
/** A file that already sends requests may keep doing so, but only to the addresses that it names today. */
const knownNetwork = (before, added) => NETWORK.test(before) && !/\bnode:(?:net|http|https|tls|dgram|dns)\b|\bWebSocket\b/.test(added) && [...hosts(added)].every((h) => hosts(before).has(h));
/** A test calls a Worker as worker.fetch(). Tests run without a network, so only the global fetch counts there. */
const quiet = (f, added, tree) => (isVerifier(f.path) ? !/(?<![.\w$])fetch\s*\(|\bnode:(?:net|http|https|tls|dgram|dns)\b|\bWebSocket\b/.test(added) : knownNetwork(tree.files.get(f.path) ?? "", added));
/** Security review of the added lines. A match is a refusal, because a small repair should need none of these. */
export function securityReview({ repo, task, patch, sealed, reviewer, clock }) {
  const tree = readTree(repo, task.target.base_sha), found = new Set(patchProblems(patch, task, tree));
  for (const f of patch.files) {
    const added = f.diff.split("\n").filter((l) => l.startsWith("+") && !l.startsWith("+++")).join("\n");
    for (const [reason, re] of RISKY) if (re.test(added) && !(reason === "uses_network" && quiet(f, added, tree))) found.add(reason);
    if (!isVerifier(f.path)) for (const [reason, re] of PRODUCT) if (re.test(added)) found.add(reason);
    if (!isVerifier(f.path) && [...added.matchAll(KNOWS_THE_TEST)].some(([m]) => !(tree.files.get(f.path) ?? "").includes(m))) found.add("knows_the_test");
    // regex.exec() is no process. In a file that can start one, any exec() may be.
    if (/\bchild_process\b/.test(f.after) && /\.exec\w*\s*\(/.test(added)) found.add("runs_process");
  }
  const list = [...found].sort(compare);
  return { decision: decide(reviewer, sealed, list.length ? "deny" : "allow", list[0] ?? "no_risky_change", clock()), findings: list };
}
