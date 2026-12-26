import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { CONTRACTS, SERVICE_ROLES, SPECIALIST_ROLES, assertContract, decisionAllows, inScope, problems } from "../../src/contracts/index.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { samples } from "../support/samples.mjs";

const with_ = (name, patch) => ({ ...structuredClone(samples[name]), ...patch });
const has = (name, value, code) => assert.ok(problems(name, value).some((p) => p.includes(code)), `${name}: expected ${code}, got ${problems(name, value)}`);

test("every contract has a valid sample and refuses unknown and missing fields", () => {
  for (const name of CONTRACTS) {
    assert.deepEqual(problems(name, samples[name]), [], name);
    has(name, with_(name, { surprise: 1 }), name === "citation" ? "oneOf" : "additionalProperties");
    const { schema: _s, ...rest } = samples[name];
    assert.notDeepEqual(problems(name, rest), [], name);
    assert.notDeepEqual(problems(name, null), [], name);
  }
  assert.throws(() => problems("nope", {}), { code: "unknown_contract" });
  assert.throws(() => assertContract("task", {}), { code: "invalid_task", kind: "usage" });
});

test("paths and scopes cannot escape the repository", () => {
  for (const path of ["/etc/passwd", "../x", "a/../b", "a/./b", "a//b", "a\\b", "a\0b", "a/", ""]) assert.notDeepEqual(problems("citation", with_("citation", { path })), [], JSON.stringify(path));
  for (const path of [".github/ci.yml", "a..b/c.js", "src/[id].ts"]) assert.deepEqual(problems("citation", with_("citation", { path })), [], path);
  const task = structuredClone(samples.task);
  task.scope.read = ["src/**"];
  has("task", task, "pattern");
  assert.equal(inScope("src/a.mjs", ["src/"]), true);
  assert.equal(inScope("src-other/a.mjs", ["src/"]), false);
  assert.equal(inScope("src/a.mjs.bak", ["src/a.mjs"]), false);
  for (const path of ["src/app/../../.github/ci.yml", "src/app/..", "src/app/./a", "src/app//a", "src/app/a\\..\\b", "src/app/a\0", "/src/app/a", "", null, ["src/app/a"]]) assert.equal(inScope(path, ["src/app/", "/", "", "src/app/.."]), false, JSON.stringify(path));
  for (const path of ["src/app/a.mjs", "src/app/a..b.mjs", "src/app/.env", "src/app/[id].ts", "src/app/b/"]) assert.equal(inScope(path, ["src/app/"]), true, path);
});

test("the schema and inScope refuse the same paths, also with a line separator", () => {
  const bad = ["a/../b", "a/./b", "a//b", "/a", "a\\b", "a\u0007", "a/\u2028/../../../etc/x", "a/\u2029/../../b", "a\u2028", "..", "a/.."];
  for (const path of bad) { const task = structuredClone(samples.task); task.scope.write = [path]; assert.ok(problems("task", task).length, JSON.stringify(path)); assert.equal(inScope(path, ["a/", path]), false, JSON.stringify(path)); }
  for (const path of ["a/b.mjs", "a/b/", "a/Größe.md", "a/❤️.md"]) { const task = structuredClone(samples.task); task.scope.write = [path]; assert.deepEqual(problems("task", task), [], path); assert.equal(inScope(path, ["a/"]), true, path); }
});

test("impossible dates and reversed ranges are refused", () => {
  has("decision", with_("decision", { decided_at: "2026-02-30T00:00:00Z" }), "impossible_date");
  has("decision", with_("decision", { expires_at: "2025-01-01T00:00:00Z" }), "time_range_reversed");
  has("citation", with_("citation", { start_line: 9, end_line: 2 }), "line_range_reversed");
  has("citation", with_("citation", { start_byte: 9, end_byte: 9 }), "byte_range_empty");
});

test("a model cannot vouch for itself, approve or grant", () => {
  const model = { id: "actor.model", role: "repository-analyst", kind: "model" };
  has("evidence", with_("evidence", { produced_by: model, trust: "reviewed" }), "model_cannot_vouch_for_itself");
  has("evidence", with_("evidence", { kind: "model-output", trust: "deterministic" }), "model_output_cannot_be_trusted");
  has("decision", with_("decision", { decided_by: model }), "approval_not_by_human");
  has("decision", with_("decision", { kind: "permission", policy_digest: "a".repeat(64), decided_by: model }), "permission_decided_by_model");
  has("evidence", with_("evidence", { admission: "admitted", citations: [], parents: [] }), "admitted_without_provenance");
});

test("task state, mode and lease stay consistent", () => {
  has("task", with_("task", { mode: "read-only" }), "read_only_task_has_write_scope");
  has("task", with_("task", { state: "running" }), "writer_without_lease");
  has("task", with_("task", { state: "expired" }), "terminal_reason_mismatch");
  has("task", with_("task", { terminal_reason: "cancelled" }), "terminal_reason_mismatch");
  has("task", with_("task", { depends_on: [samples.task.id] }), "task_depends_on_itself");
});

test("a receipt cannot claim more than its checks show", () => {
  const skip = structuredClone(samples.receipt);
  skip.checks.push({ id: "check.browser", argv: null, required: true, outcome: "skipped", exit_code: null, output_digest: null });
  skip.counts.skipped = 1;
  has("receipt", skip, "result_does_not_follow_from_checks");
  assert.deepEqual(problems("receipt", { ...skip, result: "incomplete" }), []);
  has("receipt", with_("receipt", { counts: { passed: 9, failed: 0, skipped: 0, not_run: 0 } }), "counts_do_not_match_checks");
  has("receipt", with_("receipt", { verifier: samples.receipt.author }), "verifier_is_author");
  const bad = structuredClone(samples.receipt);
  bad.checks[0].exit_code = 1;
  has("receipt", bad, "passed_check_with_nonzero_exit");
});

test("a decision allows only its exact subject, kind and time", () => {
  const subject = { a: 1 };
  const d = with_("decision", { subject: { kind: "patch", digest: digest(subject) } });
  const ask = { kind: "human-approval", subjectKind: "patch", subject, at: "2026-01-02T00:00:00Z" };
  assert.deepEqual(decisionAllows(d, ask), { ok: true, reason: "allowed" });
  assert.equal(decisionAllows(d, { ...ask, subject: { a: 2 } }).reason, "subject_changed");
  assert.equal(decisionAllows(d, { ...ask, kind: "review" }).reason, "wrong_decision_kind");
  assert.equal(decisionAllows(d, { ...ask, at: d.expires_at }).reason, "decision_expired");
  assert.equal(decisionAllows(d, { ...ask, at: "2025-12-31T00:00:00Z" }).reason, "not_yet_valid");
  assert.equal(decisionAllows(d, { ...ask, at: "soon" }).reason, "invalid_time");
  assert.equal(decisionAllows({ ...d, outcome: "abstain" }, ask).reason, "not_allowed");
  assert.equal(decisionAllows(null, ask).reason, "invalid_decision");
});

test("only a tool acts as the broker or the verification runner, and none of them is a person", () => {
  for (const role of ["capability-broker", "verification-runner", "pr-submitter"]) {
    const by = (kind, over = {}) => problems("decision", with_("decision", { kind: "permission", policy_digest: "a".repeat(64), decided_by: { id: "actor.x", role, kind }, ...over }));
    assert.deepEqual(by("tool"), [], role);
    assert.ok(by("tool", { kind: "human-approval" }).includes("rule:approval_not_by_human"), role);
    if (role !== "pr-submitter") for (const kind of ["human", "model"]) assert.notDeepEqual(by(kind), [], `${role} ${kind}`);
  }
});

test("services and specialists are separate, and a new role has to be put in one of them", () => {
  const roles = JSON.parse(readFileSync(new URL("../../contracts/schemas/common.v1.schema.json", import.meta.url), "utf8")).$defs.role.enum;
  assert.deepEqual([...SERVICE_ROLES], ["capability-broker", "verification-runner", "pr-submitter"]);
  assert.equal(SPECIALIST_ROLES.length, 16);
  assert.deepEqual([...SPECIALIST_ROLES, ...SERVICE_ROLES, "human-owner"].sort(), [...roles].sort());
});
