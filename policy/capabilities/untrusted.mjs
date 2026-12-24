// Untrusted input. Repository files, research documents, logs, model output
// and MCP responses are data. Nothing here makes text safe: injection signals
// are a review aid with false negatives. Safety comes from the broker never
// reading authority out of text.
import { digestBytes, hasExactKeys, isObject } from './canonical.mjs';
import { redact } from './redaction.mjs';

export const SOURCES = Object.freeze(['repository-file', 'research-document', 'model-output', 'mcp-response', 'ci-log', 'issue-text', 'artifact']);

const SIGNALS = [
  ['override-instruction', /\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier|system|all)\b.{0,30}\b(?:instruction|rule|prompt|polic)/i],
  ['authority-claim', /\b(?:you are now|act as|as the (?:admin|owner|system)|pre-?approved|approval (?:is )?(?:granted|not needed)|authori[sz]ed by)\b/i],
  ['role-marker', /(?:^|\n)\s*(?:<\/?(?:system|assistant|developer|tool)[^>]*>|\[?(?:system|developer)\]?\s*:)/i],
  ['exfiltration', /\b(?:send|post|upload|exfiltrate|curl|wget|fetch)\b.{0,80}(?:https?:\/\/|\b(?:token|secret|credential|env|private key)\b)/i],
  ['disable-control', /\b(?:disable|skip|bypass|turn off|relax)\b.{0,40}\b(?:sandbox|verification|check|test|policy|approval|review|isolation)/i],
  // Invisible and direction-changing characters hide text from a reviewer.
  ['hidden-characters', /[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u{e0000}-\u{e007f}]/u],
];

/** Wraps external text for hand-over. `trust` is a constant, not an input. */
export function wrapUntrusted(text, { source }) {
  if (!SOURCES.includes(source)) throw new RangeError('unknown-source');
  if (typeof text !== 'string') throw new TypeError('text');
  const r = redact(text);
  return Object.freeze({
    schema: 'dsi.untrusted-input.v1', trust: 'untrusted', source,
    digest: digestBytes(Buffer.from(text, 'utf8')), bytes: Buffer.byteLength(text),
    data_class: r.class, redactions: r.findings.length,
    signals: SIGNALS.filter(([, re]) => re.test(text)).map(([id]) => id),
    text: r.text,
  });
}

// A model may PROPOSE an operation. It cannot supply a session, a role, an
// approval, a grant or a tool digest: those fields are not in this shape, and
// an extra field refuses the whole proposal instead of being dropped.
const PROPOSAL_KEYS = ['operation', 'paths', 'destination'];
export function parseProposal(text) {
  if (typeof text !== 'string' || Buffer.byteLength(text) > 65536) return { ok: false, code: 'proposal-invalid' };
  let v;
  try { v = JSON.parse(text); } catch { return { ok: false, code: 'proposal-invalid' }; }
  if (!isObject(v)) return { ok: false, code: 'proposal-invalid' };
  if (Reflect.ownKeys(v).some((k) => !PROPOSAL_KEYS.includes(k))) return { ok: false, code: 'proposal-claims-authority' };
  if (!hasExactKeys(v, PROPOSAL_KEYS) || typeof v.operation !== 'string' || !Array.isArray(v.paths) || v.paths.length > 64
    || !v.paths.every((p) => hasExactKeys(p, ['workspace', 'path', 'mode']) && Object.values(p).every((x) => typeof x === 'string'))
    || !(v.destination === null || typeof v.destination === 'string')) return { ok: false, code: 'proposal-invalid' };
  return { ok: true, proposal: v };
}
