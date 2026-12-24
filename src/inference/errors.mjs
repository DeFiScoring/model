// Typed failures of the inference gateway (#10). Each code has a class and says whether the same
// request may succeed later. A message never carries prompt text, model output or a file path.
import { DsiError } from "../lib/errors.mjs";

const T = (cls, retryable) => Object.freeze({ class: cls, retryable });
export const ERRORS = Object.freeze({
  invalid_request: T("request", false),
  unsupported_role: T("request", false),
  context_exceeded: T("request", false),
  capability_unsupported: T("request", false),
  duplicate_attempt: T("request", false),

  policy_denied: T("policy", false),
  model_not_approved: T("policy", false),
  no_qualified_route: T("policy", false),
  remote_denied: T("policy", false),

  insufficient_memory: T("capacity", false),
  overloaded: T("capacity", true),
  budget_exceeded: T("capacity", false),
  meter_unavailable: T("capacity", true),

  cancelled: T("stopped", false),
  timeout: T("stopped", true),
  halted: T("stopped", false),

  backend_unavailable: T("backend", true),
  backend_error: T("backend", true),
  backend_identity_mismatch: T("backend", false),

  malformed_output: T("output", false),
  schema_mismatch: T("output", false),
  truncated: T("output", false),
  refused_by_model: T("output", false),
  empty_output: T("output", false),
  usage_missing: T("output", false),
  output_limit_exceeded: T("output", false),
});
/** Exit-code kind for each class. */
const KIND = Object.freeze({ request: "usage", policy: "refused", capacity: "refused", stopped: "failed", backend: "unavailable", output: "failed" });
const known = (code) => (Object.hasOwn(ERRORS, code) ? code : "backend_error");

export class InferenceError extends DsiError {
  constructor(code, detail) {
    const c = known(code);
    super(KIND[ERRORS[c].class], c);
    this.name = "InferenceError";
    this.class = ERRORS[c].class;
    this.retryable = ERRORS[c].retryable;
    if (detail !== undefined) this.detail = detail;
  }
}
export const failure = (code, detail) => {
  const c = known(code);
  return { code: c, class: ERRORS[c].class, retryable: ERRORS[c].retryable, ...(detail !== undefined ? { detail } : {}) };
};

/** Runtime port code (INT-049 spelling) to ours. */
export const FROM_RUNTIME = Object.freeze({
  "invalid-request": "invalid_request", "invalid-provider": "backend_unavailable", "provider-unknown": "backend_unavailable",
  "provider-ambiguous": "invalid_request", "remote-not-approved": "remote_denied", "model-not-approved": "model_not_approved",
  "model-unsupported": "backend_identity_mismatch", "capability-unsupported": "capability_unsupported", "context-exceeded": "context_exceeded",
  "capabilities-invalid": "backend_error", cancelled: "cancelled", timeout: "timeout", "provider-unavailable": "backend_unavailable",
  "provider-error": "backend_error", "malformed-output": "malformed_output",
});
/** Scheduler port result (INT-053 spelling) to ours. */
export function fromScheduler({ outcome, code }) {
  if (["cancelled", "timeout", "halted", "overloaded", "output_limit_exceeded"].includes(outcome)) return outcome;
  if (outcome === "runtime_error") return code === "malformed_runtime_output" ? "malformed_output" : "backend_error";
  return {
    invalid_task: "invalid_request", prompt_too_large: "context_exceeded", duplicate_task_id: "duplicate_attempt",
    context_too_large: "context_exceeded", insufficient_memory: "insufficient_memory", hardware_unknown: "insufficient_memory",
  }[code] ?? "no_qualified_route";
}
