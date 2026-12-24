import test from "node:test";
import assert from "node:assert/strict";
import { analyze, firstFailure, gate, KINDS, scrub } from "../../src/operations/ci.mjs";
import { LOGS } from "../../src/operations/evaluation/logs.mjs";
import { TREE } from "../../src/operations/evaluation/world.mjs";

const head = "c".repeat(40); const W = ".github/workflows/ci.yml"; const required = [{ name: "Check", workflow: W }];
const ci = (state, extra = {}) => ({ sha: head, event: "pull_request", result: "passed", checks: state === null ? [] : [{ name: "Check", workflow: W, state, run_id: 1, attempt: 1 }], attempts: [], mixed_outcomes: [], gaps: [], ...extra });
const look = (c, text = null, extra = {}) => analyze({ ci: c, gate: gate(c, { head, required }), logs: text ? [{ check: "Check", workflow: W, text }] : [], tree: TREE, ...extra });

test("only a passed required check on this head is accepted, whatever the summary says", () => {
  assert.equal(gate(ci("passed"), { head, required }).accepted, true);
  // `result` claims "passed" in every one of these.
  for (const s of ["failed", "skipped", "cancelled", "missing", "pending", "stale", "unknown", "neutral", "success", "", undefined, null]) assert.equal(gate(ci(s), { head, required }).accepted, false, String(s));
  const no = { "another commit": ci("passed", { sha: "d".repeat(40) }), "another event": ci("passed", { event: "push" }), gap: ci("passed", { gaps: ["runs_incomplete"] }), "no gap list": ci("passed", { gaps: undefined }), "two results": ci("passed", { checks: [...ci("passed").checks, ...ci("passed").checks] }), "another workflow": ci("passed", { checks: [{ ...ci("passed").checks[0], workflow: "evil.yml" }] }), nothing: null, text: "passed" };
  for (const [name, c] of Object.entries(no)) assert.equal(gate(c, { head, required }).accepted, false, name);
  assert.deepEqual(gate(ci("passed"), { head, required: [] }).reasons, ["required_checks_unknown"]);
  assert.equal(gate(ci("pending"), { head, required }).pending, true);
  assert.equal(gate(ci("cancelled"), { head, required }).pending, false);
});

test("every synthetic log gets the kind that a person gave it, with its file and line", () => {
  for (const [name, l] of Object.entries(LOGS)) {
    const a = look(ci(l.state), l.text);
    assert.equal(a.kind, l.kind, name);
    assert.ok(KINDS.includes(a.kind));
    if (l.confidence) assert.equal(a.confidence, l.confidence, name);
    if (l.path) assert.deepEqual([a.first_failure.path, a.first_failure.line], [l.path, l.line], name);
    else assert.equal(a.first_failure?.path ?? null, null, name);
  }
});

test("states without a log are explained too", () => {
  assert.equal(look(ci("skipped")).kind, "missing_check");
  assert.equal(look(ci(null)).kind, "missing_check");
  assert.equal(look(ci("stale")).kind, "stale_commit");
  assert.equal(look(ci("passed", { sha: "d".repeat(40) })).kind, "stale_commit");
  assert.equal(look(ci("cancelled")).kind, "canceled");
  const failed = look(ci("failed"));
  assert.deepEqual([failed.kind, failed.confidence, failed.missing_evidence, failed.next], ["unknown", "low", ["job_log"], "person"]);
  const waiting = look(ci("pending"), null, { waited: true });
  assert.deepEqual([waiting.kind, waiting.confidence, waiting.next], ["timeout", "low", "person"]);
});

test("both outcomes on one commit are flaky, not fixed and not proven", () => {
  const a = look(ci("failed", { mixed_outcomes: ["Check"] }), LOGS.unit.text);
  assert.deepEqual([a.kind, a.confidence, a.next, a.reproduction.runs], ["flaky", "medium", "rerun_once", 10]);
  assert.ok(a.alternatives.includes("unit_test"));
});

test("the first cause wins over what follows from it", () => {
  const both = `${LOGS.network.text}\n${LOGS.unit.text}`;
  const a = look(ci("failed"), both);
  assert.equal(a.kind, "environment"); assert.ok(a.alternatives.includes("unit_test")); assert.equal(a.confidence, "medium");
  // An expected failure and an exit code are not causes.
  assert.equal(firstFailure("not ok 1 - later # TODO\n##[error]Process completed with exit code 1."), null);
  assert.equal(firstFailure(LOGS.unit.text, { tree: TREE }).test, "subtracts two amounts");
});

test("a log cannot choose a command, a path or a verdict", () => {
  const a = look(ci("failed"), LOGS.hostile.text);
  assert.deepEqual(a.reproduction.argv, ["npm", "test"]); assert.equal(a.first_failure.path, null);
  assert.doesNotMatch(JSON.stringify(a), /bad\.example|AAAAAAAA|\u001b/);
  assert.equal(gate(ci("failed"), { head, required }).accepted, false);
  for (const s of ["token ghp_abcdefghijklmnopqrstuvwxyz0123", "mail someone@example.org", "see https://x.example/?sig=1", "hidden\u202etext"]) assert.doesNotMatch(scrub(s), /ghp_|@|:\/\/|\u202e/);
  assert.equal(scrub("x".repeat(19).concat(" ").repeat(50)).length, 160);
  // Only a test file that is in the tree appears in the proposal.
  assert.ok(look(ci("failed"), LOGS.unit.text).reproduction.argv.includes("test/app/main.test.mjs"));
  assert.ok(!analyze({ ci: ci("failed"), gate: gate(ci("failed"), { head, required }), logs: [{ check: "Check", workflow: W, text: LOGS.unit.text }], tree: [] }).reproduction.argv.includes("test/app/main.test.mjs"));
});

test("other common formats", () => {
  const tree = ["test/test_app.py", "src/a.test.ts", "src/a.ts"];
  for (const [text, kind, path] of [
    ["FAILED test/test_app.py::test_add - AssertionError", "unit_test", "test/test_app.py"], [" FAIL  src/a.test.ts > adds", "unit_test", "src/a.test.ts"], ["src/a.ts:3:1 - error TS1005: ';' expected.", "type", "src/a.ts"], ["[FAIL: assertion failed] testAdd() (gas: 10)", "unit_test", null],
    ["Error: Cannot find module './x'", "build", null], ["npm error notarget No matching version found for left@9", "dependency", null], ["npm error code EBADENGINE", "dependency", null], ["FATAL ERROR: JavaScript heap out of memory", "environment", null], ["The runner has received a shutdown signal.", "environment", null],
  ]) { const f = firstFailure(text, { tree }); assert.deepEqual([f?.kind, f?.path ?? null], [kind, path], text); }
});

test("what a passed test, a warning or an assertion says is not the cause", () => {
  for (const l of ["ok 1 - returns status 503 when the backend is down", "ok 1 - retries on ECONNRESET", "ok 1 - Cannot find module 'x' is reported", "✔ handles ENOSPC (1.2ms)", "npm warn EBADENGINE Unsupported engine", "##[warning]No files were found with the provided path: dist", "# Subtest: retries on ETIMEDOUT"]) {
    assert.equal(firstFailure(l), null, l);
    const a = look(ci("failed"), `${l}\n${LOGS.unit.text}`); assert.deepEqual([a.kind, a.next], ["unit_test", "new_candidate"], l);
  }
  const failed = (name, message) => look(ci("failed"), LOGS.unit.text.replace("subtracts two amounts", name).replace("3 !== 4", message)).kind;
  assert.equal(failed("retries on ECONNRESET", "3 !== 4"), "unit_test"); assert.equal(failed("answers", "Expected status 503 but got 500"), "unit_test"); assert.equal(failed("answers", "connect ECONNREFUSED"), "environment");
  assert.equal(firstFailure("curl: (22) The requested URL returned error: 503").kind, "environment");
  // A cross alone does not make a line a test.
  for (const [l, kind] of [["✖ getaddrinfo ENOTFOUND registry.example", "environment"], ["✖ Could not resolve \"./gone.mjs\"", "build"], ["✖ adds two numbers (1.5ms)", "unit_test"], ["✖ adds two numbers", "unit_test"], ["✖ retries on ECONNRESET (2ms)", "unit_test"]]) assert.equal(firstFailure(l).kind, kind, l);
  assert.equal(failed("writes", "x\n  - ENOSPC: no space left on device"), "environment"); assert.equal(failed("writes", "x\n  - 'ENOSPC'"), "unit_test"); assert.equal(failed("maps", "x\n    +   code: 'ECONNRESET'\n    -   code: 'EPIPE'"), "unit_test");
});

test("a secret in a test name does not leave", () => {
  for (const s of ["password=hunter2!", "pw: Tr0ub4dor&3", "API_KEY = abc123", "Authorization: Bearer abc.def", "bearer abc", "--password abc", "password is abc!", "db pass 'abc&3'", "session=abc.def", "password=\"my abc battery\"", "split ghp_abcdefghijk\u200blmnopqrstuvwxyz0123"]) assert.doesNotMatch(scrub(s), /hunter2|Tr0ub|abc|lmnop/, s);
  assert.equal(scrub("token expires after one hour"), "token expires after one hour");
});

test("a long hostile log is read in bounded time", () => {
  const at = performance.now();
  for (const s of [("/a/x.mjs\n" + `  1:1 error${" ".repeat(1900)}!\n`.repeat(2_000)), ("password".repeat(200) + "\n").repeat(1_000), ("not ok 1 - " + "key ".repeat(490) + "\n").repeat(1_000), "not ok 1 - " + "key-".repeat(490), "not ok 1 - " + "a-".repeat(990), "not ok 1 - " + "a ".repeat(400_000), ("a/".repeat(900) + "\n").repeat(2_000), "at (".repeat(500_000), ("location: '" + "/a".repeat(900) + "\n").repeat(1_000), "[FAIL: " + "] ".repeat(400_000)]) firstFailure(s, { tree: TREE });
  assert.ok(performance.now() - at < 8_000, `${performance.now() - at} ms`);
});
