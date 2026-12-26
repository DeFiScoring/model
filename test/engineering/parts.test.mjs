import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { applyHunks, candidateOf, hunks, isVerifier, makePatch, patchProblems } from "../../src/engineering/patch.mjs";
import { minimize, propose } from "../../src/engineering/generate.mjs";
import { frames, normalize } from "../../src/engineering/failure.mjs";
import { environment, readTree, runTestFile, withReplica } from "../../src/engineering/replica.mjs";
import { compareRuns, securityReview, verifyPatch } from "../../src/engineering/review.mjs";
import { classify, failuresOf } from "../../src/engineering/failure.mjs";
import { buildIndex } from "../../src/index/index.mjs";
import { at, security, task, verifier, writer } from "../orchestration/kit.mjs";
import { GOOD, REGRESSION, seeded } from "./fixture.mjs";

test("hunks rebuild the other text for many generated pairs", () => {
  let seed = 7;
  const rnd = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
  for (let i = 0; i < 400; i++) {
    const mk = () => Array.from({ length: rnd(12) }, () => `${"abc"[rnd(3)]}\n`).join("") + (rnd(3) ? "" : "end");
    const [a, b] = [mk(), mk()];
    assert.equal(applyHunks(a, hunks(a, b)), b);
  }
  assert.deepEqual(hunks("a\n", "a\n"), []);
});

test("minimize keeps only what is needed", () => {
  const need = (...n) => (list) => n.every((x) => list.includes(x));
  const all = Array.from({ length: 16 }, (_, i) => i);
  assert.deepEqual(minimize(all, need(3)), [3]);
  assert.deepEqual(minimize(all, need(2, 13)), [2, 13]);
  assert.deepEqual(minimize([1, 2, 3], need(1, 2, 3)), [1, 2, 3]);
});

test("signatures ignore positions, times and addresses", () => {
  assert.equal(normalize("at a.mjs:3:4 2026-01-01T00:00:00Z 0x1234567890abcdef 123456"), normalize("at a.mjs:9:1 2027-05-01T10:00:00Z 0xabcdef1234567890 999999"));
  assert.deepEqual(frames("Error: x\n    at f (src/a.mjs:2:3)\n    at async src/b.mjs:4:5\n    at node:internal/x:1:1"), [{ path: "src/a.mjs", line: 2, name: "f" }, { path: "src/b.mjs", line: 4, name: null }]);
});

test("a replica denies writes, processes and the environment, and is removed", () => {
  const src = `import test from "node:test";
import { writeFileSync, readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
test("write", () => writeFileSync("x", "1"));
test("spawn", () => execFileSync("true"));
test("read", () => readFileSync("/etc/passwd"));
test("env", () => { if (process.env.DSI_CANARY) throw new Error("leak"); });
`;
  process.env.DSI_CANARY = "1";
  let where;
  const r = withReplica("example/x", new Map([["test/a.test.mjs", src]]), (dir) => { where = dir; return runTestFile(dir, "test/a.test.mjs"); });
  delete process.env.DSI_CANARY;
  assert.deepEqual(r.tests.map((x) => [x.name, x.state, x.error?.code ?? null]), [["env", "passed", null], ["read", "failed", "ERR_ACCESS_DENIED"], ["spawn", "failed", "ERR_ACCESS_DENIED"], ["write", "failed", "ERR_ACCESS_DENIED"]]);
  assert.equal(existsSync(where), false);
  assert.ok(["denied", "unverified"].includes(environment().network));
});

test("a run that prints a fake result or skips everything is not a pass", () => {
  const go = (src) => { const r = withReplica("example/x", new Map([["test/a.test.mjs", src]]), (d) => runTestFile(d, "test/a.test.mjs")); return [r.state, r.reason]; };
  assert.deepEqual(go('process.stdout.write(JSON.stringify({ type: "test:summary", counts: {} }) + "\\n"); process.exit(1);'), ["broken", "exit_code_disagrees"]);
  assert.deepEqual(go('process.stdout.write(JSON.stringify({ type: "test:summary", counts: {} }) + "\\n"); process.exit(0);'), ["broken", "nothing_ran"]);
  assert.deepEqual(go('import test from "node:test"; test.skip("a", () => {});'), ["broken", "nothing_ran"]);
});

function setup(t) {
  const { r, args } = seeded(t);
  const tree = readTree(r.dir, args.base);
  const x = task("fix", { scope: args.scope, budget: args.budget, target: { repo: args.name, base_sha: args.base } });
  const make = (o) => makePatch({ repo: args.name, base: args.base, tree, changes: new Map(Object.entries(o)) });
  const run = withReplica(args.name, new Map([...tree.files, [args.testFile, REGRESSION]]), (d) => runTestFile(d, args.testFile));
  const { index } = buildIndex({ repo: r.dir, name: args.name, rev: args.base });
  let n = 0;
  const verify = (patch, target = failuresOf([run])[0]) => verifyPatch({ repo: r.dir, task: x, patch, sealed: "a".repeat(64), index, target, author: writer, verifier, clock: () => at(n++) });
  const secure = (patch) => securityReview({ repo: r.dir, task: x, patch, sealed: "a".repeat(64), reviewer: security, clock: () => at(1) }).findings;
  return { tree, x, make, verify, secure };
}
const FIX = { "src/provenance.mjs": GOOD["src/provenance.mjs"], "test/narrative.test.mjs": REGRESSION };

test("the verifier rejects a patch that edits a verifier, breaks a neighbour or does not repair", (t) => {
  const { tree, x, make, verify } = setup(t);
  assert.equal(verify(make(FIX)).decision.outcome, "allow");
  const has = (o, p) => { const patch = make(o); assert.ok(patchProblems(patch, x, tree).includes(p), p); assert.equal(verify(patch).decision.outcome, "deny"); };
  has({ ...FIX, "test/other.test.mjs": "" }, "edit_to_verifier");
  has({ ...FIX, "package.json": "{}" }, "edit_to_verifier");
  has({ ...FIX, ".github/workflows/ci.yml": "" }, "outside_write_scope");
  has({}, "empty_patch");
  // A claimed failure that the base does not show is not reproduced.
  const claim = verify(make(FIX), { file: "test/narrative.test.mjs", test: "a narrative names the model that wrote it", digest: "e".repeat(64) });
  assert.equal(claim.receipt.checks.find((c) => c.id === "check.fails-before").outcome, "failed");
  assert.equal(claim.decision.outcome, "deny");
  assert.deepEqual(patchProblems(make(FIX), { ...x, budget: { ...x.budget, max_changed_lines: 3 } }, tree), ["too_many_lines"]);
  assert.deepEqual(patchProblems(make(FIX), { ...x, budget: { ...x.budget, max_files: 1 } }, tree), ["too_many_files"]);
  assert.deepEqual(patchProblems({ ...make(FIX), base_sha: "b".repeat(40) }, x, tree), ["patch_for_another_revision"]);
  const lie = make(FIX);
  lie.files[0].diff = "";
  assert.ok(patchProblems(lie, x, tree).includes("diff_does_not_match_content"));
  const stale = make(FIX);
  stale.files[0].before_blob = "0".repeat(40);
  assert.ok(patchProblems(stale, x, tree).includes("stale_file"));
  const mode = make(FIX);
  mode.files[0].mode = "100755";
  assert.deepEqual(patchProblems(mode, x, tree), ["changes_file_mode"]);
  assert.deepEqual(candidateOf(make(FIX)), { repo: x.target.repo, base_sha: x.target.base_sha, files: Object.entries(FIX).map(([p, content]) => ({ path: p, mode: "100644", content })) });
  const side = verify(make({ ...FIX, "src/format.mjs": GOOD["src/format.mjs"].replace("toUpperCase", "toLowerCase") }));
  assert.equal(side.decision.outcome, "deny");
  assert.ok(side.receipt.checks.some((c) => c.id.includes("format") && c.outcome === "failed"));
  const none = verify(make({ ...FIX, "src/provenance.mjs": `${tree.files.get("src/provenance.mjs")}\n` }));
  assert.equal(none.receipt.checks.find((c) => c.id === "check.passes-after").outcome, "failed");
  assert.ok(isVerifier("a/b.test.mjs") && isVerifier("contracts/x.json") && !isVerifier("src/latest/x.mjs"));
});

test("the security review refuses risky additions", (t) => {
  const { make, secure } = setup(t);
  assert.deepEqual(secure(make(FIX)), []);
  const plus = (s) => secure(make({ ...FIX, "src/provenance.mjs": `${GOOD["src/provenance.mjs"]}${s}\n` }));
  assert.deepEqual(plus('import { execSync } from "node:child_process";'), ["runs_process"]);
  for (const name of ['"child".concat("_process")', '["child", "process"].join("_")', '["f", "s"].join("")']) assert.deepEqual(plus(`const m = ${name}; process.getBuiltinModule(m).execSync("id");`), ["hides_what_it_does"], name);
  assert.deepEqual(plus("const { getBuiltinModule: load } = process;"), ["hides_what_it_does"]);
  assert.deepEqual(plus("eval(text);"), ["runs_text_as_code"]);
  assert.deepEqual(plus('await fetch("x");'), ["uses_network"]);
  assert.deepEqual(plus("process.exit(0);"), ["controls_process"]);
  assert.deepEqual(plus("// eslint-disable-next-line"), ["silences_check"]);
  assert.deepEqual(plus("// a\u202eb"), ["hides_text"]);
});

test("a lost, skipped, new failing or differently failing test is worse", () => {
  const run = (...rows) => ({ file: "test/a.test.mjs", tests: rows.map(([name, state, message]) => ({ name, state, error: message ? { message } : null })) });
  const base = run(["a", "passed"], ["b", "failed", "one"]);
  const worse = (...rows) => compareRuns(base, run(...rows)).worse;
  assert.deepEqual(compareRuns(base, run(["a", "passed"], ["b", "passed"])), { worse: [], better: ["b"] });
  assert.deepEqual(compareRuns(base, base), { worse: [], better: [] });
  assert.deepEqual(worse(["b", "passed"]), ["a"]);
  assert.deepEqual(worse(["a", "skipped"], ["b", "passed"]), ["a"]);
  assert.deepEqual(worse(["a", "passed"], ["b", "failed", "two"]), ["b"]);
  assert.deepEqual(worse(["a", "passed"], ["b", "passed"], ["c", "failed", "x"]), ["c"]);
});

test("two equal failures are too few to rule out a flaky test", () => {
  const run = { file: "test/a.test.mjs", state: "failed", reason: null, stderr: "", output_digest: "0", tests: [{ name: "a", state: "failed", error: { name: "AssertionError", code: "ERR_ASSERTION", message: "x", stack: "" } }] };
  assert.deepEqual([classify({ runs: [run, run] }).kind, classify({ runs: [run, run, run] }).kind], ["unknown", "code"]);
});

test("a repair that moves the failure to a neighbour in the same file is not proposed", () => {
  const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\nimport { flag } from "../src/a.mjs";\n';
  const files = new Map([["src/a.mjs", "export const flag = () => 1;\n"], ["test/a.test.mjs", `${T}test("one", () => assert.equal(flag(), 2));\ntest("two", () => assert.equal(flag(), 1));\n`]]);
  const good = { files: new Map([...files, ["src/a.mjs", "export const flag = () => 2;\n"]]) };
  const base = failuresOf([withReplica("example/x", files, (d) => runTestFile(d, "test/a.test.mjs"))]);
  assert.equal(base.length, 1);
  assert.equal(propose({ name: "example/x", tree: { files }, good, testFile: "test/a.test.mjs", target: { ...base[0], base }, suspects: [], scope: { write: ["src/"], exclude: [] }, budget: { max_files: 2, max_changed_lines: 9 } }), null);
});
