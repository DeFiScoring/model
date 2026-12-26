// What a second independent review of the engineering application found: code that knows it is tested, changes that no test calls,
// wrapped system errors, a guard that is switched off, secrets in test names, and patches that a file system would not accept.
import assert from "node:assert/strict";
import test from "node:test";
import { behaviour, reached } from "../../src/engineering/app/behaviour.mjs";
import { buildBundle, claimProblems } from "../../src/engineering/app/bundle.mjs";
import { runWorkflow } from "../../src/engineering/app/evaluation/run.mjs";
import { SCENARIOS } from "../../src/engineering/app/evaluation/scenarios.mjs";
import { inspect } from "../../src/engineering/app/inspect.mjs";
import { failuresOf } from "../../src/engineering/failure.mjs";
import { buildIndex } from "../../src/index/index.mjs";
import { WHOLE, makePatch, wholeChange } from "../../src/engineering/patch.mjs";
import { repair } from "../../src/engineering/repair.mjs";
import { readTree, runTestFile, withReplica } from "../../src/engineering/replica.mjs";
import { securityReview, verifyPatch } from "../../src/engineering/review.mjs";
import { samples } from "../support/samples.mjs";
import { at, security, verifier, writer } from "../orchestration/kit.mjs";
import { code, setup } from "./app/kit.mjs";
import { BROKEN, GOOD, REGRESSION, seeded } from "./fixture.mjs";

const T = "test/x.test.mjs", P = "src/x.mjs", HEAD = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';
function compare(before, after, body = "x.f(1)", more = {}) {
  const files = new Map([["package.json", '{"type":"module"}'], [P, before], [T, `${HEAD}import * as x from "../src/x.mjs";\ntest("t", async () => { await ${body}; });\n`], ...Object.entries(more)]);
  return behaviour({ name: "example/x", tree: { files }, patch: { files: [{ path: P, after, before_blob: "a" }] }, tests: [T] }).found.map((f) => f.text);
}

test("code that answers a test differently is a question, however it finds out", () => {
  const old = 'export const f = (s) => String(s).replace(" ", "-");\n', right = 'String(s).replaceAll(" ", "-")', wrong = 'String(s).replace(" ", "-")';
  for (const knows of ['new Error().stack.includes(".test.mjs")', 'process.argv.some((a) => a.endsWith(".test.mjs"))', 'globalThis["pro" + "cess"].argv.at(-1).includes("test")'])
    assert.ok(compare(old, `export const f = (s) => (${knows} ? ${right} : ${wrong});\n`, 'x.f("a b c")').some((t) => /answers differently while the test runs: f\("a b c"\) gives "a-b-c" in the test and gives "a-b c" outside/.test(t)), knows);
  assert.deepEqual(compare(old, `export const f = (s) => ${right};\n`, 'x.f("a b c")').filter((t) => /while the test runs/.test(t)), []);
  // Old code whose answer depends on earlier calls did so before the patch.
  const counts = "let n = 0;\nexport const f = (a) => (n += 1) * 0 + (n > 1 ? a : a + 1);\n";
  assert.deepEqual(compare(counts, `${counts}// More.\n`, "[x.f(1), x.f(1)]").filter((t) => /while the test runs/.test(t)), []);
});

test("product code that looks for the test is refused, and code that did so before is not", (t) => {
  const { args } = seeded(t), tree = readTree(args.repo, args.base), p = "src/provenance.mjs", task = { ...structuredClone(samples.task), scope: args.scope, budget: args.budget, target: { repo: args.name, base_sha: args.base } };
  const ask = (text, before = tree.files.get(p), path = p) => securityReview({ repo: args.repo, task, patch: makePatch({ repo: args.name, base: args.base, tree, changes: new Map([[path, text + before]]) }), sealed: "a".repeat(64), reviewer: security, clock: () => at(1) }).findings.includes("knows_the_test");
  for (const text of ['const t = new Error().stack.includes("x");\n', 'const t = (new Error()).stack;\n', "const o = {}; Error.captureStackTrace(o);\n", 'const t = process.argv[1].endsWith("s");\n', 'const t = name.endsWith(".test.mjs");\n', "const t = /\\.test\\.mjs$/.test(name);\n", "const t = env.NODE_TEST_CONTEXT;\n", "const t = import.meta.main;\n"]) assert.ok(ask(text), text);
  for (const text of ["const ok = /a+/.test(name);\n", "const latest = contest.spec;\n", "const t = error.stack;\n"]) assert.ok(!ask(text), text);
  assert.ok(!ask('const t = name.endsWith(".test.mjs");\n', "", "test/new.test.mjs"), "a test may name a test");
  // The line moves in this patch, so it is an added line, but the file had the same text before.
  const own = 'export const t = (name) => name.endsWith(".test.mjs");\n', b = seeded(t, { ...BROKEN, "src/list.mjs": `${own}export const a = 1;\n` }), old = readTree(b.args.repo, b.args.base);
  const moved = (after) => securityReview({ repo: b.args.repo, task: { ...task, target: { repo: b.args.name, base_sha: b.args.base } }, patch: makePatch({ repo: b.args.name, base: b.args.base, tree: old, changes: new Map([["src/list.mjs", after]]) }), sealed: "a".repeat(64), reviewer: security, clock: () => at(1) }).findings.includes("knows_the_test");
  assert.ok(!moved(`export const a = 1;\n${own}`)); assert.ok(moved(`${own}export const a = 1;\nexport const s = (n) => n.endsWith(".spec.mjs");\n`));
});

test("an exported function that uses the change and that no test calls is named", () => {
  const old = "const LIMIT = 20;\nexport const f = (n) => Math.min(n, LIMIT);\nconst top = () => LIMIT;\nexport function retries(n) {\n  return Math.min(n, top());\n}\nexport const other = (a) => a;\n", after = old.replace("20", "30");
  const [text] = compare(old, after).filter((t) => /no test that ran calls/.test(t)); assert.match(text, /`retries` uses what changed/); assert.doesNotMatch(text, /other|`f`/);
  assert.deepEqual(compare(old, after, "[x.f(1), x.retries(1)]").filter((t) => /no test that ran calls/.test(t)), []);
  assert.deepEqual(reached(old, after, "javascript"), { functions: ["f", "retries"], values: [] });
  assert.deepEqual(reached("const a = 1;\nconst g = () => a;\nexport { g };\n", "const a = 2;\nconst g = () => a;\nexport { g };\n", "javascript").functions, ["g"]);
  const value = "export const MAX = 3;\nexport const f = (a) => a;\n", user = { "src/user.mjs": 'import { MAX } from "./x.mjs";\nexport const most = () => MAX;\n' };
  assert.ok(compare(value, value.replace("3", "4"), "x.f(1)", user).some((t) => /`MAX` changed and src\/user\.mjs uses it too/.test(t)));
  assert.ok(!compare(value, value.replace("=> a;", "=> a + 0;"), "x.f(1)", user).some((t) => /uses it too/.test(t)));
});

test("a system error that product code wraps is still the environment, and never gets a patch", async (t) => {
  const { args } = seeded(t, { ...BROKEN, "src/client.mjs": 'import net from "node:net";\nexport const load = () => new Promise((_, no) => { net.connect(1, "127.0.0.1").on("error", (cause) => no(new Error("could not load", { cause }))); });\n' });
  const ask = (body) => repair({ ...args, testName: null, testFile: "test/client.test.mjs", regression: `${HEAD}import { load } from "../src/client.mjs";\ntest("loads", async () => { ${body} });\n` });
  for (const body of ["await load();", "try { await load(); } catch (e) { throw new Error('again', { cause: e }); }", "try { await load(); } catch (e) { throw new AggregateError([new Error('first'), e], 'both'); }"]) { const r = await ask(body); assert.deepEqual([r.status, r.patch, r.classification.kind, r.classification.reason], ["stopped", null, "environment", "system_error"], body); assert.equal(r.classification.tests[0].test, "loads"); }
});

test("a file that does not load is named by its cause", async (t) => {
  const { args } = seeded(t, { ...BROKEN, "src/bad.mjs": "export const a = ;\n", "src/lost.mjs": 'import "./gone.mjs";\n' });
  const kind = async (text) => { const { classification: c, patch } = await repair({ ...args, testName: null, testFile: "test/load.test.mjs", regression: `${HEAD}${text}\ntest("t", () => {});\n` }); assert.equal(patch, null); return `${c.kind} ${c.reason}`; };
  assert.equal(await kind('import "not-installed";'), "environment module_not_found");
  assert.equal(await kind('import "../src/none.mjs";'), "broken_code own_module_missing"); assert.equal(await kind('import "../src/lost.mjs";'), "broken_code own_module_missing");
  assert.equal(await kind('import "./helper.mjs";'), "test_or_fixture own_module_missing");
  assert.equal(await kind('import "../src/bad.mjs";'), "broken_code syntax_error"); assert.equal(await kind("const = 1;"), "test_or_fixture syntax_error");
  assert.equal(await kind('import { nothing } from "../src/format.mjs";'), "broken_code export_missing");
});

test("a guard whose condition changed is a question, also when each throw is still there", () => {
  const before = "export function sum(rows) {\n  if (!Array.isArray(rows)) throw new TypeError('rows');\n  return rows.reduce((a, b) => a - b, 0);\n}\n";
  const ask = (after) => inspect({ family: "node_service", patch: { files: [{ path: P, after }] }, tree: { files: new Map([[P, before]]) } }).map((x) => x.id);
  assert.deepEqual(ask(before.replace("!Array.isArray(rows)", "!Array.isArray(rows) && rows === null").replace("a - b", "a + b")), ["guard_changed"]);
  assert.deepEqual(ask(before.replace("a - b", "a + b")), []); assert.deepEqual(ask(before.replace("(!Array.isArray(rows))", "(!Array.isArray(\n    rows\n  ))").replace("(\n    rows\n  )", "(rows)")), []);
  assert.deepEqual(ask(before.replace("  if (!Array.isArray(rows)) throw new TypeError('rows');\n", "")), ["guard_removed"]);
});

test("a patch that deletes, renames or leaves the repository is a refusal with a reason", () => {
  const tree = { files: new Map([[P, "1;\n"]]), blobs: new Map([[P, "a"]]), modes: new Map([[P, "100644"]]) }, make = (changes) => () => makePatch({ repo: "example/x", base: "a".repeat(40), tree, changes: new Map(changes) });
  for (const gone of [null, undefined]) assert.throws(make([[P, gone], ["src/y.mjs", "1;\n"]]), { kind: "refused", code: "patch_deletes_a_file" });
  for (const p of ["../x.mjs", "/etc/x", "src//x.mjs", "src/./x.mjs", "src\\x.mjs", "", "src/"]) assert.throws(make([[p, "1;\n"]]), { kind: "refused", code: "patch_path_unclear" }, p);
  assert.equal(make([["src/[id].mjs", "1;\n"], [".config/a.mjs", "1;\n"]])().files.length, 2);
});

test("a secret in the name or the message of a test does not reach the task, the report or the dossier", async (t) => {
  const key = `s${"k-"}SYNTHETICSECRET0000000000`, { args, store } = seeded(t), regression = REGRESSION.replace("a narrative names", `${key} names`);
  const { patch, ...report } = await repair({ ...args, taskId: "task.secret", regression }); assert.ok(patch); assert.ok(report.questions[0].text.startsWith(WHOLE)); assert.ok(!JSON.stringify([report, store.get("task.secret")]).includes(key));
  // A question names an exported function, and its name can look like a key.
  const name2 = `AK${"IA"}SYNTHETIC0000000`, extra = `export const ${name2} = (run) => describeSource(run);\n`, b = seeded(t, { "src/provenance.mjs": BROKEN["src/provenance.mjs"] + extra }, { "src/provenance.mjs": GOOD["src/provenance.mjs"] + extra }), asked = await repair(b.args);
  assert.equal(asked.status, "verified"); assert.ok(asked.questions.some((q) => /no test that ran calls it/.test(q.text))); assert.ok(!JSON.stringify(asked.questions).includes(name2));
  const s = setup(t, "node_service"), { path, content } = s.input.request.test, name = Object.values(s.input.request.cases)[0];
  const named = s.prepare({ request: { ...s.input.request, cases: Object.fromEntries(Object.entries(s.input.request.cases).map(([k, v]) => [k, v === name ? `${v} ${key}` : v])), test: { path, content: content.replaceAll(name, `${name} ${key}`) } } }).dossier;
  assert.deepEqual([named.status, named.reasons.map((r) => r.reason)], ["stopped", ["secret_in_a_test_name"]]);
  // In a message it is replaced, and the work goes on. The test itself holds it as well, so only what is told about the run is compared.
  const told = s.prepare({ request: { ...s.input.request, test: { path, content: content.replace(/^import .*\n/, (l) => `${l}process.on("exit", () => {});\n`).replaceAll("assert.equal(", `((a, b) => assert.equal(a, b, "token ${key}"))(`).replaceAll("assert.deepEqual(", `((a, b) => assert.deepEqual(a, b, "token ${key}"))(`) } } }).dossier;
  assert.equal(told.status, "ready", JSON.stringify(told.reasons)); assert.ok(JSON.stringify(told.reproduction).includes("token ")); assert.ok(!JSON.stringify(told.reproduction).includes(key));
});

test("the verifier runs both sides again, and so does the repair", async (t) => {
  const { r, args } = seeded(t), tree = readTree(r.dir, args.base), patch = makePatch({ repo: args.name, base: args.base, tree, changes: new Map([["src/provenance.mjs", GOOD["src/provenance.mjs"]], [args.testFile, REGRESSION]]) });
  const task = { ...structuredClone(samples.task), scope: args.scope, budget: args.budget, target: { repo: args.name, base_sha: args.base } }, { index } = buildIndex({ repo: r.dir, name: args.name, rev: args.base });
  const first = withReplica(args.name, new Map([...tree.files, [args.testFile, REGRESSION]]), (d) => runTestFile(d, args.testFile)), [target] = failuresOf([first]);
  const verify = (run) => { let n = 0; return verifyPatch({ repo: r.dir, task, patch, sealed: "a".repeat(64), index, target, author: writer, verifier, clock: () => at(n++), run }); };
  assert.equal(verify(runTestFile).decision.outcome, "allow");
  // The first look at each side is right, and a later one is not.
  let seen = 0; const late = verify((d, f) => { const x = runTestFile(d, f); return f === args.testFile && x.state === "passed" && ++seen === 4 ? first : x; });
  assert.equal(late.decision.outcome, "deny"); assert.deepEqual(late.receipt.checks.filter((c) => c.outcome === "failed").map((c) => c.id), ["check.same-answer-each-time"]);
  let calls = 0; const passes = { ...runTestFile, ...first, state: "passed", exit_code: 0, tests: first.tests.map((x) => ({ ...x, state: "passed", error: null })) };
  const rep = await repair({ ...args, run: (d, f) => (++calls > 10 ? passes : runTestFile(d, f)) });
  assert.deepEqual([rep.status, rep.patch, rep.classification.kind], ["stopped", null, "flaky"]);
});

test("a writer that removes a file ends with a person, not with a crash", async (t) => {
  const { default: path } = await import("node:path"), { Workbench, proposals, taskFor } = await import("../../src/engineering/app/workbench.mjs");
  const s = setup(t, "kv_cache"), ready = s.prepare(), who = (id, role) => ({ id, role, kind: "tool" }), stamp = "2026-01-05T08:00:00Z";
  const actors = { lead: who("lead.lin", "lead-orchestrator"), writer: who("writer.wes", "typescript-cloudflare-engineer"), verifier: who("verifier.vic", "test-simulation-engineer"), security: who("security.sue", "security-reviewer") };
  for (const [i, [change, why]] of [[{ "src/settings.mjs": null }, /candidate_deletes_a_file/], [{ "../x.mjs": "1;\n" }, /candidate_path_unclear/]].entries()) {
    const b = new Workbench({ dir: path.join(s.dir, `b${i}`), anchorDir: path.join(s.dir, `a${i}`), clone: s.clone, actors, writer: proposals([change]), clock: { now: () => Date.parse(stamp) } }); b.save(ready);
    const task = taskFor(ready, { wf: "wf.one", at: stamp });
    try { await assert.rejects(b.tools.prepare({ id: "wf.one", task, repo: task.target.repo, base_sha: task.target.base_sha, author: actors.writer, candidates: [], patch_digest: null, receipt: null, verdict: null, analysis: null, round: 0 }), why); } finally { b.close(); }
  }
  assert.throws(() => setup(t, "kv_cache").prepare({ name: "example/other" }), code("wrong_repository"));
});

test("no patch ends without the question about the whole change", async (t) => {
  // Each family, also the one for documents that runs no test. The scripted reviewer answers, so the bundle is ready.
  for (const s of SCENARIOS.filter((x) => x.id.endsWith("-repaired"))) {
    let seen; await runWorkflow(s, { onBundle: (x) => { seen = x; } }); const { bundle, parts } = seen, whole = bundle.unknown.filter((u) => u.kind === "question" && u.text.startsWith(WHOLE));
    assert.equal(whole.length, 1, s.id); assert.equal(bundle.ready, true, s.id);
    const others = buildBundle({ ...parts, answers: parts.answers.filter((a) => a.question !== whole[0].id) }); assert.deepEqual([others.ready, others.blockers], [false, ["questions_not_answered"]], s.id);
    if (s.id !== "node-service-repaired") continue;
    // A model that approved the patch signs the same answer. The other questions stay answered.
    const [mine] = parts.answers.filter((a) => a.question === whole[0].id), as = (by) => buildBundle({ ...parts, signer: (e, subject) => (e === mine.envelope ? by : parts.signer(e, subject)) }), model = parts.view.verdict.accepted[0].by;
    assert.deepEqual(bundle.answers.find((a) => a.question === whole[0].id).kind, "human"); assert.match(seen.text, /The whole change: `owner\.ola` \(person\)/);
    const writer = parts.view.author.id, them = parts.view.author_person;
    for (const by of [{ id: model, person: "m", kind: "model" }, model, { id: "x", person: "x", kind: "tool" }, { person: "ann", kind: "human" }, { id: "ann", kind: "human" }, { id: " ", person: "ann", kind: "human" }, { id: "ann", person: "\u200b", kind: "human" }, { id: writer.toUpperCase(), person: "ann", kind: "human" }, { id: `${writer}\u200b`, person: "ann", kind: "human" }, { id: "second.account", person: them.toUpperCase(), kind: "human" }, null]) assert.deepEqual([as(by).ready, as(by).blockers], [false, ["questions_not_answered"]], JSON.stringify(by));
    assert.equal(as({ id: "ann.one", person: "ann", kind: "human" }).ready, true);
    // Somebody takes the question out of the receipt.
    const view = { ...parts.view, receipt: { ...parts.view.receipt, limitations: parts.view.receipt.limitations.filter((l) => !l.includes(WHOLE)) } }, less = buildBundle({ ...parts, view });
    assert.equal(less.ready, false); assert.ok(less.blockers.includes("whole_change_not_asked")); assert.ok(claimProblems({ ...bundle }, { ...parts, view }).includes("ready_without_the_whole_change"));
  }
  // Another file uses the changed one, and the question names it. So does the report of the repair, also when nothing else is asked.
  const patch = { files: [{ path: "src/format.mjs" }, { path: "test/a.test.mjs" }] }, edge = (from, to) => ({ from: { path: from }, to: { path: to } });
  assert.match(wholeChange({ patch, edges: [edge("src/narrative.mjs", "src/format.mjs"), edge("test/format.test.mjs", "src/format.mjs"), edge("src/other.mjs", "src/else.mjs")] }), /It is in src\/format\.mjs\. src\/narrative\.mjs uses it and was not compared/);
  const { questions } = await repair(seeded(t).args); assert.match(questions[0].text, /^Did you read the whole change\? It is in src\/provenance\.mjs\. src\/narrative\.mjs uses it/);
});

test("an error of the system is known by its code", async () => {
  const { classify } = await import("../../src/engineering/failure.mjs");
  for (const c of ["EACCES", "EPERM", "EROFS", "EDQUOT", "EIO", "EHOSTUNREACH", "EADDRINUSE", "EPIPE", "CERT_HAS_EXPIRED", "UND_ERR_CONNECT_TIMEOUT"]) {
    const run = (stack) => ({ file: T, state: "failed", tests: [{ name: "t", state: "failed", error: { name: "Error", message: "m", code: c, stack } }] }), kind = (stack) => classify({ runs: [run(stack), run(stack), run(stack)] }).kind;
    assert.equal(kind("Error: m\n    at Object.openSync (node:fs:573:18)"), "environment", c); assert.equal(kind("Error: m\n    at read (src/x.mjs:1:2)"), "code", c);
  }
});
