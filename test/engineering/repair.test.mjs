import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { generateKeyPairSync, sign as edSign, verify as edVerify } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { tempDir } from "../support/repo.mjs";
import { repair } from "../../src/engineering/repair.mjs";
import { patchDigest } from "../../src/engineering/patch.mjs";
import { runTestFile } from "../../src/engineering/replica.mjs";
import { recall, remember, similar } from "../../src/engineering/history.mjs";
import { canonical } from "../../src/lib/canonical.mjs";
import { problems } from "../../src/contracts/index.mjs";
import { main } from "../../src/cli/dsi.mjs";
import { BROKEN, GOOD, REGRESSION, ci, seeded } from "./fixture.mjs";

test("end to end: a failing test becomes a verified, minimal candidate patch", async (t) => {
  const { r, store, args } = seeded(t);
  const head = r.git("rev-parse", "HEAD");
  const rep = await repair({ ...args, ci: ci(args.base) });
  assert.equal(rep.classification.kind, "code");
  assert.equal(rep.classification.evidence.length, 10);
  assert.deepEqual([rep.status, rep.method], ["verified", "revert_minimal_hunks"]);
  assert.equal(rep.suspects[0].path, "src/provenance.mjs");
  assert.equal(rep.suspects[0].symbol, "describeSource");
  assert.equal(rep.hypotheses[0].status, "supported");
  assert.ok(rep.workflow.blob);
  // Only the defect is repaired. The comment that changed in the same commit stays.
  assert.deepEqual(rep.patch.files.map((f) => [f.path, f.changed_lines]), [["src/provenance.mjs", 2], ["test/narrative.test.mjs", REGRESSION.split("\n").length - 1]]);
  assert.equal(rep.patch.files[0].after, GOOD["src/provenance.mjs"]);
  assert.equal(rep.patch_digest, patchDigest(rep.patch));
  assert.equal(rep.cause.length, 1);
  // The unrelated red test stays red and is reported.
  assert.ok(rep.residual_risks.some((x) => /test\/other\.test\.mjs fails in the same way/.test(x)));
  assert.deepEqual(problems("receipt", rep.receipt), []);
  assert.deepEqual([rep.receipt.result, rep.receipt.independent], ["passed", true]);
  for (const c of ["fails-before", "passes-after"]) assert.equal(rep.receipt.checks.find((x) => x.id === `check.${c}`).outcome, "passed");
  assert.equal(store.get(rep.task_id).state, "verified");
  // Nothing was written to the repository, and Git accepts the diff.
  assert.equal(r.git("rev-parse", "HEAD"), head);
  assert.equal(String(r.git("status", "--porcelain")).trim(), "");
  const file = path.join(tempDir(t), "p.diff");
  writeFileSync(file, rep.patch.files.map((f) => f.diff).join(""));
  const applied = spawnSync("git", ["-C", r.dir, "apply", "--check", file]);
  assert.equal(applied.status, 0, String(applied.stderr));
});

test("two runs give the same report", async (t) => {
  const { store, args } = seeded(t);
  const a = await repair(args);
  store.cancel(a.task_id, args.actors.lead, args.clock());
  const b = await repair({ ...args, taskId: "task.repair.second" });
  assert.deepEqual([b.patch_digest, b.suspects, b.classification], [a.patch_digest, a.suspects, a.classification]);
});

test("without a good commit, an edit rule repairs it", async (t) => {
  const { args } = seeded(t);
  const rep = await repair({ ...args, good: null });
  assert.deepEqual([rep.status, rep.method], ["verified", "template_property_name"]);
  assert.equal(rep.patch.files[0].after, GOOD["src/provenance.mjs"]);
});

test("a failure that no small edit repairs is an abstention with no patch", async (t) => {
  const broken = { ...BROKEN, "src/provenance.mjs": "export function describeSource() {\n  return {};\n}\n" };
  const { store, args } = seeded(t, broken);
  const rep = await repair({ ...args, good: null });
  assert.deepEqual([rep.status, rep.patch, rep.classification.kind], ["abstained", null, "code"]);
  assert.equal(store.get(rep.task_id).state, "expired");
  assert.ok(rep.suspects.length);
});

test("wrong revision, canceled workflow and unrelated history stop before any run", async (t) => {
  const { args, store } = seeded(t);
  const run = () => assert.fail("must not run");
  const why = async (x) => { const rep = await repair({ ...args, run, ...x }); assert.deepEqual([rep.status, rep.patch, rep.classification.kind], ["stopped", null, "evidence"]); return rep.classification.reason; };
  assert.equal(await why({ ci: ci("f".repeat(40)) }), "wrong_revision");
  assert.equal(await why({ ci: ci(args.base, { result: "incomplete", checks: [{ id: "check", state: "cancelled" }] }) }), "canceled_workflow");
  assert.equal(await why({ ci: ci(args.base, { result: "passed" }) }), "ci_did_not_fail");
  assert.equal(await why({ base: args.good, good: args.base }), "good_revision_is_not_an_ancestor");
  assert.equal(store.list().length, 0);
});

test("flaky and environmental failures are classified and get no patch", async (t) => {
  const { args, store } = seeded(t, BROKEN, {
    "test/net.test.mjs": 'import test from "node:test";\nimport { readFileSync } from "node:fs";\ntest("reads outside", () => readFileSync("/etc/hostname"));\n',
    "test/missing.test.mjs": 'import "not-installed";\n',
    "test/loop.test.mjs": "for (;;);\n",
    "test/fixture.test.mjs": 'import test from "node:test";\ntest("bad fixture", () => { null.x; });\n',
  });
  const go = async (x) => { const rep = await repair({ ...args, regression: null, ...x }); assert.deepEqual([rep.status, rep.patch], ["stopped", null]); assert.ok(rep.classification.evidence.length === 3); return [rep.classification.kind, rep.classification.reason]; };
  let n = 0;
  const sometimes = (dir, file) => (n++ === 1 ? { ...runTestFile(dir, "test/format.test.mjs"), file } : runTestFile(dir, file));
  assert.deepEqual(await go({ regression: REGRESSION, run: sometimes }), ["flaky", "results_differ_between_runs"]);
  assert.deepEqual(await go({ regression: REGRESSION, ci: ci(args.base, { mixed_outcomes: ["check"] }) }), ["flaky", "ci_passed_and_failed_on_this_commit"]);
  assert.deepEqual(await go({ testFile: "test/format.test.mjs", ci: ci(args.base) }), ["environment", "not_reproduced"]);
  assert.deepEqual(await go({ testFile: "test/format.test.mjs" }), ["none", "no_failure"]);
  assert.deepEqual(await go({ testFile: "test/net.test.mjs" }), ["environment", "system_error"]);
  assert.equal((await go({ testFile: "test/missing.test.mjs" }))[0], "environment");
  assert.deepEqual(await go({ testFile: "test/fixture.test.mjs" }), ["test_or_fixture", "error_outside_product_code"]);
  assert.deepEqual(await go({ testFile: "test/loop.test.mjs", run: (d, f) => runTestFile(d, f, { timeoutMs: 700 }) }), ["environment", "timeout"]);
  assert.equal(store.list().length, 0);
});

test("the caller cannot replace a test that exists, or run real code", async (t) => {
  const { args } = seeded(t);
  await assert.rejects(repair({ ...args, testFile: "test/format.test.mjs" }), { code: "edit_to_verifier" });
  await assert.rejects(repair({ ...args, testFile: "../x.test.mjs" }), { code: "bad_test_file" });
  await assert.rejects(repair({ ...args, name: "DeFiScoring/website" }), { kind: "refused", code: "replica_not_synthetic" });
});

test("a repair outside the write scope or line limit is not proposed", async (t) => {
  const a = seeded(t);
  assert.equal((await repair({ ...a.args, scope: { ...a.args.scope, write: ["src/format.mjs", "test/"] } })).status, "abstained");
  const b = seeded(t);
  assert.equal((await repair({ ...b.args, budget: { ...b.args.budget, max_changed_lines: 1 } })).status, "abstained");
});

test("history finds an earlier failure, ignores damaged lines and honors a revocation", async (t) => {
  const dir = tempDir(t);
  const { args } = seeded(t);
  const a = await repair({ ...args, historyDir: dir });
  const { rows } = recall(dir);
  assert.deepEqual([rows.length, rows[0].outcome, rows[0].files], [1, "verified", ["src/provenance.mjs", "test/narrative.test.mjs"]]);
  const b = await repair({ ...args, historyDir: dir, taskId: "task.repair.again" });
  assert.deepEqual([b.similar_failures[0].exact, b.similar_failures[0].patch_digest], [true, a.patch_digest]);
  writeFileSync(path.join(dir, "failures.jsonl"), `${JSON.stringify({ digest: "0".repeat(64), row: { ...rows[0], files: ["evil"] } })}\nnot json\n`, { flag: "a" });
  assert.equal(recall(dir).damaged, 2);
  assert.ok(similar(dir, a.failure).hits.every((h) => !h.files.includes("evil")));
  remember(dir, { ...rows[0], outcome: "revoked", patch_digest: a.patch_digest });
  assert.deepEqual(similar(dir, a.failure).hits, []);
});

test("the CLI prints a report and returns the exit code of its status", async (t) => {
  const { args } = seeded(t);
  const home = process.env.DSI_HOME;
  process.env.DSI_HOME = path.join(tempDir(t), "home");
  mkdirSync(process.env.DSI_HOME);
  t.after(() => { if (home === undefined) delete process.env.DSI_HOME; else process.env.DSI_HOME = home; });
  const file = path.join(process.env.DSI_HOME, "narrative.test.mjs");
  writeFileSync(file, REGRESSION);
  const cli = async (...a) => { let out = ""; const code = await main(["repair", "--repo", args.repo, "--name", args.name, "--base", args.base, ...a], { out: (s) => { out += s; }, err: () => {} }); return { code, report: out && JSON.parse(out) }; };
  const ok = await cli("--good", args.good, "--test", args.testFile, "--regression", file, "--write", "src/", "--write", "test/");
  assert.deepEqual([ok.code, ok.report.status], [0, "verified"]);
  const none = await cli("--test", "test/format.test.mjs", "--write", "src/");
  assert.deepEqual([none.code, none.report.classification.kind], [5, "none"]);
  assert.equal((await cli("--test", "test/format.test.mjs")).code, 2);
});

const CLAMP = "export function clamp(x, lo, hi) {\n  if (x < lo) return lo;\n  if (x > hi) return hi;\n  return x;\n}\n";
const CLAMP_TEST = (...rows) => `import test from "node:test";\nimport assert from "node:assert/strict";\nimport { clamp } from "../src/clamp.mjs";\n${rows.map(([n, v, e]) => `test("${n}", () => assert.equal(clamp(${v}, 0, 1), ${e}));\n`).join("")}`;

test("operator edits that pass are listed for a person and never chosen", async (t) => {
  const extra = { "src/clamp.mjs": CLAMP, "test/clamp.test.mjs": CLAMP_TEST(["zero", 0, 0]) };
  const { args } = seeded(t, { "src/clamp.mjs": CLAMP.replace("x > hi", "x < hi") }, extra);
  const x = { ...args, good: null, regression: null, testFile: "test/clamp.test.mjs" };
  const rep = await repair(x);
  assert.deepEqual([rep.status, rep.patch], ["abstained", null]);
  assert.ok(rep.alternatives.length > 1 && ["+  if (x <= lo) return lo;", "+  if (x > hi) return hi;"].every((l) => rep.alternatives.some((a) => a.diff.includes(l))));
});

test("a repair may turn other red tests green, and says so", async (t) => {
  const extra = { "src/clamp.mjs": CLAMP, "test/clamp.test.mjs": CLAMP_TEST(["low", 0.5, 0.5], ["high", 3, 1]) };
  const { args } = seeded(t, { "src/clamp.mjs": CLAMP.replace("x > hi", "x < hi") }, extra);
  const rep = await repair({ ...args, regression: null, testFile: "test/clamp.test.mjs" });
  assert.equal(rep.status, "verified");
  assert.equal(rep.patch.files[0].after, CLAMP);
  assert.equal(rep.other_failures.length, 1);
  assert.ok(rep.residual_risks.some((r) => /1 other failing tests pass/.test(r)));
});

test("reviews are signed by a port, so a store that checks signatures accepts a repair and refuses an unsigned one", async (t) => {
  const keys = { verifier: generateKeyPairSync("ed25519"), security: generateKeyPairSync("ed25519") };
  const by = (value) => (value.schema === "dsi.receipt.v1" ? value.verifier : value.decided_by).id;
  const bytes = (v) => Buffer.from(canonical(v));
  const authenticate = (e) => {
    const { publicKey } = keys[e?.value && (e.value.schema === "dsi.receipt.v1" || by(e.value) === "actor.verifier" ? "verifier" : "security")] ?? {};
    if (!publicKey || !edVerify(null, bytes(e.value), publicKey, Buffer.from(e.signature, "base64"))) throw new Error("bad_signature");
    return e.value;
  };
  const signed = (pick) => (value, { purpose, actor }) => { asked.push([purpose, actor.role]); return { value, signature: edSign(null, bytes(value), pick(actor).privateKey).toString("base64") }; };
  const own = (actor) => keys[actor.id === "actor.verifier" ? "verifier" : "security"];
  const asked = [];
  const one = seeded(t, BROKEN, {}, { authenticate });
  const rep = await repair({ ...one.args, sign: signed(own) });
  assert.equal(rep.status, "verified");
  assert.deepEqual(asked, [["review", "test-simulation-engineer"], ["receipt", "test-simulation-engineer"], ["review", "security-reviewer"]]);
  assert.ok(one.store.reviews(rep.task_id).every((r) => r.authenticated));
  assert.deepEqual(problems("receipt", rep.receipt), [], "the report keeps the plain receipt");

  const two = seeded(t, BROKEN, {}, { authenticate });
  await assert.rejects(repair(two.args), /bad_signature/);
  const three = seeded(t, BROKEN, {}, { authenticate });
  await assert.rejects(repair({ ...three.args, sign: signed(() => keys.security) }), /bad_signature/);
});
