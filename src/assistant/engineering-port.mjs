// What the engineering application (#17) may ask of a local model (#13): an explanation with checked claims, or edits as text.
//
// It is read-only. It returns data, holds no path that can be written, and offers no tools to the model. The caller
// puts edits through its own scheduler, sandbox, tests and reviews, as it does for edits from any other author.
import { assertContract, utcMillis } from "../contracts/index.mjs";
import { decisionFrom } from "../intake/kit.mjs";
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { answerAs, metered, proposeEdits } from "./specialists.mjs";

/** What a person approves: this model file, these limits, reading only. Any other value needs another approval. */
export const portSubject = ({ model_id, model_digest, limits }) => digest({ schema: "dsi.read-only-inference.v1", model_id, model_digest, limits, writes: false, tools: false, hosted: false });

/**
 * backend: from createBackend(). limits: { calls, tokens }, for the whole life of the port.
 * approval: a signed envelope of a Decision of kind "human-approval" for portSubject(). authenticate checks it, as for research.
 */
export function createReadOnlyPort({ backend, limits, approval, authenticate, clock }) {
  if (!backend) fail("refused", "no_model_is_qualified");
  if (typeof authenticate !== "function") fail("refused", "approval_not_authenticated");
  if (!Number.isSafeInteger(limits?.calls) || limits.calls < 1 || !Number.isSafeInteger(limits?.tokens) || limits.tokens < 1) fail("usage", "port_limits");
  const subject = portSubject({ ...backend, limits: { calls: limits.calls, tokens: limits.tokens } });
  const approved = () => {
    const now = clock();
    let d;
    try { d = assertContract("decision", decisionFrom(authenticate, approval, { purpose: "read-only-inference", subject, at: new Date(now).toISOString() })); } catch { return fail("refused", "approval_not_valid"); }
    if (d.kind !== "human-approval" || d.outcome !== "allow" || d.decided_by.kind !== "human" || d.subject.digest !== subject) fail("refused", "approval_not_valid");
    if (!(utcMillis(d.decided_at) <= now && now < utcMillis(d.expires_at))) fail("refused", "approval_not_valid");
  };
  approved();
  let calls = 0, tokens = 0;
  /** The approval is checked before every call, so an expired or revoked one stops the next call. */
  async function guarded(work) {
    approved();
    if (calls >= limits.calls || tokens >= limits.tokens) fail("refused", "port_limit_reached");
    calls++;
    const left = limits.tokens - tokens, m = metered(backend.infer, { tokens: left });
    try { return await work(m.infer); } finally { tokens += m.calls() ? m.tokens() ?? left : 0; }
  }
  return Object.freeze({
    qualified: false, synthetic: backend.synthetic, model_digest: backend.model_digest,
    explain: (query, { source, ctx, specialist = "repository-analyst" }) => guarded((infer) => answerAs(specialist, query, { source, infer, ctx })),
    /** Returns { status, reason, changes: Map(path -> text) }. The Workbench takes changes as it takes them from any writer. */
    proposeEdits: (request, o = {}) => guarded((infer) => proposeEdits(request, { infer, classification: o.classification })),
    used: () => ({ calls, tokens, limits: { ...limits } }),
  });
}
