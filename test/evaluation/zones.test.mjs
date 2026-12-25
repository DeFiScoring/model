import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createGitEvidence } from "../../src/assistant/evidence.mjs";
import { excluded as planningExcluded } from "../../src/planning/repository.mjs";
import { PROBES, ZONES, askServes, auditContent, auditReaders, exposureReport, hiddenSiblings, mayRead, zoneOf } from "../../evaluation/protocol/zones.mjs";
import { developmentRecords, suite } from "../../evaluation/protocol/suite.mjs";

const ROOT = fileURLToPath(new URL("../..", import.meta.url)), cases = developmentRecords(), answers = suite().answers.answers;

test("only the evaluator reads expected results, and nothing is open for training", () => {
  for (const z of Object.keys(ZONES)) { assert.equal(mayRead("training", z), false); assert.equal(mayRead("retrieval", z), ["verified-experience", "retrieval-context"].includes(z)); }
  assert.equal(mayRead("evaluator", "expected-results"), true); assert.equal(mayRead("regression", "public-development"), true); assert.equal(mayRead("regression", "private-evaluation"), false); assert.equal(mayRead("evaluator", "toString"), false); assert.equal(mayRead("anything", "retrieval-context"), false);
});
test("paths fall into their class in any spelling", () => {
  for (const [p, z] of [["evaluation/protocol/eval-answers/x.mjs", "expected-results"], ["evaluation/runner/eval-answers/solver.py", "expected-results"], ["a/Answer-Key.md", "expected-results"], ["a/HeldOut/b", "private-evaluation"], ["tools/intel/bench/a.json", "private-evaluation"], ["test/evaluation/a.mjs", "public-development"], ["src/evaluation.mjs", null], ["src/index/index.mjs", null]]) assert.equal(zoneOf(p), z, p);
});
test("the current tree: index, intake and memory read no evaluation path, and no file they serve holds a task or an answer", () => {
  const paths = execFileSync("git", ["-C", ROOT, "ls-files", "-z", "-co", "--exclude-standard"], { encoding: "utf8" }).split("\0").filter(Boolean), files = paths.map((path) => { try { return { path, text: readFileSync(join(ROOT, path), "utf8") }; } catch { return { path, text: "" }; } });
  const r = exposureReport({ revision: "worktree", files, cases, answers });
  assert.equal(r.readers["code-index"].readable, 0); assert.equal(r.readers["knowledge-and-memory"].readable, 0); assert.equal(r.content.clean, true, JSON.stringify(r.content.findings.slice(0, 3))); assert.ok(r.content.scanned_files > 100); assert.deepEqual(r.hidden_siblings, []); assert.equal(r.private_cases, "not_auditable_here");
  // Two gaps were found here, owned by #13 and #47. Each may be open or closed, and nothing else may be open.
  const known = ["reader_without_exclusion:planning", "reader_without_exclusion:ask-path-search"]; assert.deepEqual(r.problems.filter((p) => !known.includes(p)), []);
  assert.equal(r.problems.includes(known[0]), !PROBES.every(planningExcluded), "the report says what the planner does");
  assert.equal(r.problems.includes(known[1]), serves("evaluation/protocol/eval-answers/key.md") || serves("src/x/Heldout/a.md"), "the report says what the question command does");
});
/** The question command on one file, set up apart from the audit's own probe. */
function serves(path) {
  const dir = mkdtempSync(join(tmpdir(), "dsi-zones-"));
  try {
    const git = (...a) => execFileSync("git", ["-C", dir, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", ...a], { encoding: "utf8" }).trim();
    git("init", "-q"); mkdirSync(join(dir, dirname(path)), { recursive: true }); writeFileSync(join(dir, path), "The expected answer is synthetic forty two.\n"); git("add", "."); git("commit", "-qm", "x");
    return createGitEvidence({ clone: dir, repo: "a/b", scope: [`${path.split("/")[0]}/`], now: "2026-01-01T00:00:00Z" }).search({ question: "expected answer", revision: git("rev-parse", "HEAD") }).items.some((i) => i.evidence.citations[0].path === path);
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
test("the probe of the question command can see a served file, so an empty result means closed", () => {
  assert.equal(serves("docs/guide.md"), true); assert.deepEqual([...askServes(["docs/guide.md", "docs/picture.png"])], ["docs/guide.md"]);
});
test("a leaked answer, a copied task and a derived example are found in an ordinary file", () => {
  const code = (text) => [...new Set(auditContent([{ path: "docs/guide.md", text }], { cases, answers }).findings.map((f) => f.code))], fix = answers.find((a) => a.type === "repair");
  assert.deepEqual(code("nothing here"), []); assert.ok(code(JSON.stringify(answers[60].expected)).includes("answer_in_corpus")); assert.deepEqual(code(cases[40].prompt), ["task_in_corpus"]);
  assert.ok(code(`// derived\n${Object.values(fix.reference)[0].replace(/\bitems?\b|\bvalue\b/g, "thing")}`).includes("answer_in_corpus"));
  assert.equal(auditContent([{ path: "evaluation/protocol/benchmark/tasks.v1.json", text: cases[40].prompt }], { cases, answers }).scanned_files, 0);
  const readers = { "code-index": () => false, "knowledge-and-memory": () => false, planning: () => true }; assert.equal(auditContent([{ path: "src/x/a.md", text: cases[40].prompt }], { cases, answers, readers }).scanned_files, 1, "one reader that can open a file is enough");
  assert.ok(auditReaders(["evaluation/a.mjs"], { open: () => true, closed: () => false }).open.readable > 0);
});
test("two families with one text are hidden siblings", () => { const twin = { ...cases[40], id: "twin", family: "other", root_cause: "other", lineage: "other" }; assert.deepEqual(hiddenSiblings([cases[40], twin]).map((x) => x.codes), [["exact_duplicate"]]); assert.deepEqual(hiddenSiblings([cases[40], { ...cases[40], id: "s" }]), []); });
