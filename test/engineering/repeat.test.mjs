import assert from "node:assert/strict";
import test from "node:test";
import { failuresOf } from "../../src/engineering/failure.mjs";
import { patchProblems } from "../../src/engineering/patch.mjs";
import { repair } from "../../src/engineering/repair.mjs";
import { ROUNDS, repeated } from "../../src/engineering/repeat.mjs";
import { restricted, writerView } from "../../src/engineering/restricted.mjs";
import { seeded } from "./fixture.mjs";

const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';
const run = (state) => ({ file: "test/a.test.mjs", state, tests: [{ name: "a", state, error: state === "failed" ? { name: "AssertionError", message: "no", stack: "" } : null }] });
const [target] = failuresOf([run("failed")]);

test("a repair counts only when both sides give the same answer in every round", () => {
  const ask = (answers) => { let n = 0; return repeated({ name: "example/a", before: new Map(), after: new Map([["src/a.mjs", ""]]), testFile: "test/a.test.mjs", target: { ...target, test: "a" }, run: () => run(answers(n++)) }); };
  const steady = (n) => (n % 2 ? "passed" : "failed");
  assert.deepEqual(ask(steady), { ok: true, rounds: ROUNDS, before_failed: ROUNDS, after_passed: ROUNDS });
  assert.deepEqual(ask((n) => (n === 6 ? "passed" : steady(n))), { ok: false, rounds: 4, before_failed: 3, after_passed: 4 });
  assert.deepEqual(ask((n) => (n === 19 ? "failed" : steady(n))), { ok: false, rounds: 10, before_failed: 10, after_passed: 9 });
});

test("a random failure next to an unrelated change never gets a patch", async (t) => {
  // It fails in the three runs of the diagnosis, and then in two of three runs. A counter outside the replica makes the case repeatable.
  let calls = 0; const { args } = seeded(t, { "src/other.mjs": "export const half = (n) => n / 4;\n" }), file = "test/pick.test.mjs", regression = `${T}import { half } from "../src/other.mjs";\ntest("pick", () => assert.equal(half(0), 0));\n`;
  const error = { name: "AssertionError", code: "ERR_ASSERTION", message: "expected 2, got 1", stack: "    at pick (src/other.mjs:1:1)" };
  const answer = () => { const bad = calls < 3 || calls % 3 !== 0; calls++; return { file, argv: [], exit_code: bad ? 1 : 0, output_digest: "0".repeat(64), state: bad ? "failed" : "passed", tests: [{ name: "pick", state: bad ? "failed" : "passed", error: bad ? error : null }] }; };
  const rep = await repair({ ...args, testFile: file, testName: null, regression, run: answer });
  assert.equal(rep.patch, null); assert.deepEqual(rep.alternatives, []); assert.ok(["stopped", "abstained"].includes(rep.status), rep.status);
});

test("a writer sees no evaluation content and no secret file, and may not change one", () => {
  const paths = ["src/a.mjs", "evaluation/x.json", "test/evaluation/x.mjs", "pkg/eval-answers/a", "HeldOut/a.mjs", "a/blind/b", "docs/Answer-Key.md", ".env", "deploy.pem"], all = (v) => new Map(paths.map((p) => [p, v]));
  const tree = { commit: "a".repeat(40), files: all("x"), blobs: all("b"), modes: all("100644") }, seen = writerView(tree);
  for (const map of [seen.files, seen.blobs, seen.modes]) assert.deepEqual([...map.keys()], ["src/a.mjs"]);
  assert.equal(tree.files.size, paths.length, "the verifier keeps every file"); assert.equal(writerView(null), null); assert.equal(restricted("src/evaluate.mjs"), false);
  const task = { target: { repo: "example/a", base_sha: tree.commit }, budget: { max_files: 5, max_changed_lines: 50 }, scope: { write: ["pkg/"], exclude: [] } };
  const patch = { repo: "example/a", base_sha: tree.commit, files: [{ path: "pkg/eval-answers/new.txt", before_blob: null, mode: "100644", after: "x\n", diff: "" }] };
  assert.ok(patchProblems(patch, task, tree).includes("restricted_file"));
});
