// Validation for the shared DSI contracts: JSON Schema plus the rules a schema cannot express.
import { readFileSync } from "node:fs";
import Ajv2020 from "ajv/dist/2020.js";
import { DsiError, fail } from "../lib/errors.mjs";
import { digest } from "../lib/canonical.mjs";

export const CONTRACTS = Object.freeze(["task", "evidence", "citation", "permission", "decision", "receipt"]);

const load = (name) => JSON.parse(readFileSync(new URL(`../../contracts/schemas/${name}.v1.schema.json`, import.meta.url), "utf8"));
const ajv = new Ajv2020({ strict: true, strictRequired: false, allErrors: true, allowUnionTypes: true });
const common = load("common");
ajv.addSchema(common);
/** Roles of the control plane. Every other role except human-owner is a specialist. */
export const SERVICE_ROLES = Object.freeze([...common.$defs.service_role.enum]);
export const SPECIALIST_ROLES = Object.freeze(common.$defs.role.enum.filter((r) => r !== "human-owner" && !SERVICE_ROLES.includes(r)));
const validators = new Map();
for (const name of ["citation", ...CONTRACTS.filter((c) => c !== "citation")]) validators.set(name, ajv.compile(load(name)));

/** Milliseconds for a contract timestamp, or NaN when the date does not exist (for example 30 February). */
export function utcMillis(value) {
  const ms = Date.parse(value);
  if (!Number.isFinite(ms)) return NaN;
  return new Date(ms).toISOString() === (value.includes(".") ? value : value.replace("Z", ".000Z")) ? ms : NaN;
}

/** The path rule of common.v1. A directory may end in "/". */
const PLAIN = /^(?!\/)(?!.*(?:^|\/)\.{1,2}(?:\/|$))(?!.*\/\/)[^\u0000-\u001f\u007f\u2028\u2029\\]+$/;
/**
 * True when a path is inside a scope: an exact path, or a prefix that ends in "/". A path such as `src/a/../../b` is in no scope,
 * so ask about the allowed scope too and never only whether a path is excluded.
 * A name without the final "/" is one file, never a directory. An excluded directory therefore needs the "/".
 */
export const inScope = (path, scopes) => typeof path === "string" && PLAIN.test(path) && scopes.some((s) => (s.endsWith("/") ? path.startsWith(s) : path === s));

const ORDER = { decision: ["decided_at", "expires_at"], permission: ["requested_at", "expires_at"], receipt: ["started_at", "finished_at"], task: ["created_at", "updated_at"] };
export const TERMINAL_STATES = Object.freeze(["verified", "rejected", "expired"]);

const RULES = {
  citation(c, add) {
    if (c.kind === "git" && c.end_line < c.start_line) add("line_range_reversed");
    if (c.kind === "git" && c.end_byte <= c.start_byte) add("byte_range_empty");
    if (c.kind === "document" && "end_char" in c.locator && c.locator.end_char <= c.locator.start_char) add("char_range_empty");
  },
  evidence(e, add) {
    if (e.kind === "model-output" && !["untrusted", "unreviewed"].includes(e.trust)) add("model_output_cannot_be_trusted");
    if (e.produced_by.kind === "model" && ["deterministic", "reviewed"].includes(e.trust)) add("model_cannot_vouch_for_itself");
    if (e.admission === "admitted" && e.trust === "untrusted") add("untrusted_evidence_admitted");
    if (e.admission === "admitted" && !e.citations.length && !e.parents.length) add("admitted_without_provenance");
    if (e.parents.includes(e.id)) add("evidence_is_its_own_parent");
    for (const c of e.citations) RULES.citation(c, add);
  },
  task(t, add) {
    if (t.mode === "read-only" && t.scope.write.length) add("read_only_task_has_write_scope");
    if (t.mode === "read-only" && t.lease) add("read_only_task_has_lease");
    if (t.mode === "write" && t.state !== "proposed" && !t.scope.write.length) add("write_task_without_write_scope");
    if (t.mode === "write" && ["leased", "running"].includes(t.state) && !t.lease) add("writer_without_lease");
    if (TERMINAL_STATES.includes(t.state) !== (t.terminal_reason !== null)) add("terminal_reason_mismatch");
    if (TERMINAL_STATES.includes(t.state) && t.lease) add("terminal_task_holds_lease");
    if (t.parent === t.id || t.depends_on.includes(t.id)) add("task_depends_on_itself");
  },
  decision(d, add) {
    if (d.kind === "human-approval" && d.decided_by.kind !== "human") add("approval_not_by_human");
    if (d.kind === "permission" && d.decided_by.kind === "model") add("permission_decided_by_model");
    if (d.kind === "permission" && d.policy_digest === null) add("permission_without_policy");
  },
  receipt(r, add) {
    const n = { passed: 0, failed: 0, skipped: 0, not_run: 0 };
    const ids = new Set();
    let blocked = false;
    for (const c of r.checks) {
      n[c.outcome]++;
      if (ids.has(c.id)) add("duplicate_check_id");
      ids.add(c.id);
      if (c.required && ["skipped", "not_run"].includes(c.outcome)) blocked = true;
      if (c.outcome === "passed" && c.exit_code !== null && c.exit_code !== 0) add("passed_check_with_nonzero_exit");
    }
    if (Object.keys(n).some((k) => n[k] !== r.counts[k])) add("counts_do_not_match_checks");
    if (r.result !== (n.failed ? "failed" : blocked || !n.passed ? "incomplete" : "passed")) add("result_does_not_follow_from_checks");
    if (r.independent && r.author.id === r.verifier.id) add("verifier_is_author");
  },
  permission() {},
};

function checkDates(value, add) {
  if (Array.isArray(value)) value.forEach((v) => checkDates(v, add));
  else if (value && typeof value === "object") for (const [k, v] of Object.entries(value)) {
    if (/_at$|^at$/.test(k) && typeof v === "string") { if (Number.isNaN(utcMillis(v))) add("impossible_date"); } else checkDates(v, add);
  }
}

/** Returns a sorted list of problems. Empty means valid. Values are never echoed, only locations. */
export function problems(name, value) {
  const validate = validators.get(name) ?? fail("usage", "unknown_contract", name);
  if (!validate(value)) return [...new Set(validate.errors.map((e) => `schema:${e.instancePath || "/"}:${e.keyword}`))].sort();
  const found = new Set();
  const add = (code) => found.add(`rule:${code}`);
  checkDates(value, add);
  const [from, to] = ORDER[name] ?? [];
  if (from && utcMillis(value[to]) < utcMillis(value[from])) add("time_range_reversed");
  RULES[name](value, add);
  return [...found].sort();
}

/** Returns the value when valid, otherwise throws a usage error that lists the problems. */
export function assertContract(name, value) {
  const list = problems(name, value);
  if (list.length) throw new DsiError("usage", `invalid_${name}`, list.slice(0, 8).join(", "));
  return value;
}

/**
 * Whether a decision allows this exact subject at this time. Everything else is a refusal:
 * a malformed decision, another subject, a non-allow outcome, not yet valid, or expired.
 */
export function decisionAllows(decision, { kind, subjectKind, subject, at }) {
  if (problems("decision", decision).length) return { ok: false, reason: "invalid_decision" };
  const now = utcMillis(at);
  if (Number.isNaN(now)) return { ok: false, reason: "invalid_time" };
  if (decision.kind !== kind) return { ok: false, reason: "wrong_decision_kind" };
  if (decision.subject.kind !== subjectKind || decision.subject.digest !== digest(subject)) return { ok: false, reason: "subject_changed" };
  if (decision.outcome !== "allow") return { ok: false, reason: "not_allowed" };
  if (now < utcMillis(decision.decided_at)) return { ok: false, reason: "not_yet_valid" };
  if (now >= utcMillis(decision.expires_at)) return { ok: false, reason: "decision_expired" };
  return { ok: true, reason: "allowed" };
}
