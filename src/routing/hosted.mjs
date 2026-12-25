// Hosted escalation, closed by default (#29).
//
// A person has to approve one exact transfer: destination, model, sanitized payload, purpose, terms,
// expiry, and token and cash caps. Even then nothing leaves this machine, because no real transport
// exists here and send() refuses one. Tests use a stub that is marked as a stub.
import { decisionAllows, utcMillis } from "../contracts/index.mjs";
import { digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { deadlineIn } from "../inference/ports.mjs";

const BLOCKED = Object.freeze([
  ["private_key", /-----BEGIN [A-Z ]*PRIVATE KEY-----/], ["credential", /\b(?:gh[opsur]_\w{20,}|github_pat_\w{20,}|sk-[\w-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[abp]-[\w-]{10,})/],
  ["credential", /\b(?:api[_-]?key|secret|token|password|authorization)\b["']?\s*[:=]\s*["']?[^\s"']{8,}/i],
  ["email", /[\w.+-]+@[\w-]+\.[\w.]+/], ["wallet_or_key", /\b0x[0-9a-fA-F]{40,}\b/], ["private_path", /(?:\/(?:home|Users|root)\/|[A-Z]:\\Users\\)/],
  ["private_link", /(?:drive|docs)\.google\.com\//], ["private_address", /\b(?:10|127|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b/],
]);
/** Finds, never edits: a payload with any of these is refused and a person has to rewrite it. */
export const payloadProblems = (text) => [...new Set(BLOCKED.filter(([, re]) => re.test(text)).map(([name]) => name))].sort();

/** The exact object a person approves. Changing any field changes its digest. */
export function consentSubject({ destination, model_id, payload, purpose, terms_digest, token_cap, cash_cap_micros, currency, expires_at, policy_digest }) {
  if (!/^(?=.{4,253}$)[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(destination ?? "")) fail("usage", "bad_destination");
  if (typeof model_id !== "string" || !/^[\w.:/-]{1,128}$/.test(model_id) || /(?:^|[-:/])latest$/.test(model_id)) fail("usage", "exact_model_required");
  if (typeof payload !== "string" || !payload) fail("usage", "bad_payload");
  if (![terms_digest, policy_digest].every((d) => /^[0-9a-f]{64}$/.test(d ?? "")) || !/^[a-z][a-z0-9_]{0,79}$/.test(purpose ?? "")) fail("usage", "incomplete_terms");
  if (![token_cap, cash_cap_micros].every((n) => Number.isSafeInteger(n) && n > 0) || !/^[A-Z]{3}$/.test(currency ?? "")) fail("usage", "caps_required");
  if (Number.isNaN(utcMillis(expires_at))) fail("usage", "expiry_required");
  return { schema: "dsi.hosted-consent.v1", destination, model_id, payload_sha256: sha256(payload), purpose, terms_digest, token_cap, cash_cap_micros, currency, expires_at, policy_digest };
}

/**
 * enabled and transport are both off by default.
 * transport: { stub: true, send({ destination, model_id, payload, max_tokens, signal }) -> { model_id, tokens, cost_micros, text } }
 */
export function createHosted({ enabled = false, transport = null, policy_digest }) {
  const spent = new Set();
  const no = (code) => ({ ok: false, code, sent: false });
  return Object.freeze({
    async send(request, { decision, classification, price_micros_per_1k_tokens = null, at, timeout_ms = 30_000 }) {
      if (enabled !== true) return no("hosted_disabled");
      if (classification !== "public") return no("source_is_not_public");
      const bad = payloadProblems(request.payload);
      if (bad.length) return no(`payload_${bad[0]}`);
      if (request.policy_digest !== policy_digest) return no("policy_changed");
      const subject = consentSubject(request);
      if (!(utcMillis(at) < utcMillis(subject.expires_at))) return no("consent_expired");
      const v = decisionAllows(decision, { kind: "human-approval", subjectKind: "permission", subject, at });
      if (!v.ok) return no(v.reason);
      const id = digest(subject);
      if (spent.has(id)) return no("consent_already_used");
      if (!Number.isFinite(price_micros_per_1k_tokens)) return no("price_unknown");
      if (Math.ceil((subject.token_cap * price_micros_per_1k_tokens) / 1000) > subject.cash_cap_micros) return no("cash_cap_too_low");
      if (transport?.stub !== true) return no("real_transfer_not_authorized");
      /* Marked as used before sending: after a timeout nobody knows whether it arrived. */
      spent.add(id);
      const { signal, clear } = deadlineIn(timeout_ms);
      let r;
      try {
        r = await Promise.race([
          transport.send({ destination: subject.destination, model_id: subject.model_id, payload: request.payload, max_tokens: subject.token_cap, signal }),
          new Promise((_, reject) => signal.addEventListener("abort", () => reject(new Error("timeout")), { once: true })),
        ]);
      } catch { return { ok: false, code: signal.aborted ? "provider_timeout" : "provider_unavailable", sent: true, cost_micros: null }; } finally { clear(); }
      const bill = { sent: true, tokens: r.tokens ?? null, cost_micros: r.cost_micros ?? null };
      if (r.model_id !== subject.model_id) return { ok: false, code: "another_model_answered", ...bill };
      if (!Number.isSafeInteger(r.tokens) || !Number.isSafeInteger(r.cost_micros)) return { ok: false, code: "usage_missing", ...bill };
      if (r.tokens > subject.token_cap || r.cost_micros > subject.cash_cap_micros) return { ok: false, code: "cap_exceeded", ...bill };
      return { ok: true, code: null, ...bill, text: r.text, stub: true };
    },
  });
}
