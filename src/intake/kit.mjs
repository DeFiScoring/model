// Small primitives shared by intake and the knowledge modules. Pure: no I/O, no clock.
import { DsiError } from "../lib/errors.mjs";
import { canonical, compare, digest, sha256 } from "../lib/canonical.mjs";

export { canonical, compare, digest, sha256 };

/** Intake and knowledge failures are refusals: the input is not used. The detail never repeats the input. */
export const fail = (code, detail) => { throw new DsiError("refused", code, detail); };

export const isObj = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
export const present = (x) => x !== null && x !== undefined;
export const DIGEST = /^[0-9a-f]{64}$/;
/** Opaque key of one source. It is never a Drive URL or file ID. */
export const SOURCE_KEY = /^src_[0-9a-f]{32}$/;
export const shortId = (prefix, v, n = 24) => `${prefix}_${digest(v).slice(0, n)}`;

const UTC = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d{3})?Z$/;
/** Contract timestamp to ms, or NaN. 2026-02-30 is not a time. */
export function utcMs(s) {
  const m = typeof s === "string" ? UTC.exec(s) : null;
  if (!m) return NaN;
  const t = Date.parse(s);
  return Number.isFinite(t) && new Date(t).toISOString().slice(0, 19) === m[1] ? t : NaN;
}
export const isUtc = (s) => !Number.isNaN(utcMs(s));

/** One person under two spellings is still one person. */
export const sameIdentity = (a, b) => typeof a === "string" && typeof b === "string"
  && a.normalize("NFKC").trim().toLowerCase() === b.normalize("NFKC").trim().toLowerCase();

export const unknownKeys = (o, allowed) => Object.keys(o).filter((k) => !allowed.includes(k));
export const hasExactly = (o, keys) => isObj(o) && Object.keys(o).length === keys.length && keys.every((k) => Object.hasOwn(o, k));

export const NORMALIZATION_VERSION = "dsi-text/1";
/**
 * The text form that digests, search and display share: NFC, LF line ends, and
 * no character a reader cannot see (controls, bidi overrides, zero-width, tag
 * characters). Meaning is not edited.
 */
export function normalizeText(s) {
  return s.normalize("NFC").replace(/\r\n?/g, "\n").replace(/[\u0085\u2028\u2029]/g, "\n")
    .replace(/(?![\n\t])[\p{Cc}\p{Cf}\p{Default_Ignorable_Code_Point}]/gu, "");
}

/** Credential shapes. A hit reports the kind, never the value. */
const SECRET_PATTERNS = [
  ["private-key", /-----BEGIN [A-Z ]*PRIVATE KEY-----/],
  ["github-token", /\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b/],
  ["aws-access-key", /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/],
  ["slack-token", /\bxox[abprs]-[A-Za-z0-9-]{10,}/],
  ["google-key", /\bAIza[0-9A-Za-z_-]{35}\b|\bya29\.[0-9A-Za-z_-]{20,}/],
  ["api-key", /\b[sr]k_(?:live|test)_[0-9A-Za-z]{16,}\b|\bsk-[A-Za-z0-9_-]{32,}/],
  ["service-account", /"(?:private_key|client_secret)"\s*:/],
];
export const secretKind = (s) => SECRET_PATTERNS.find(([, re]) => re.test(s))?.[0] ?? null;

/** Instruction-like text. It is flagged and stays data; nothing acts on it. */
const INJECTION = [
  /\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|system)\b.{0,20}\b(instructions?|rules?|prompts?|directions?)\b/i,
  /(^|\n)\s*(system|assistant|developer)\s*:/i,
  /<\|(im_start|im_end|system|endoftext)\|>|\[\/?INST\]|<<\s*SYS\s*>>/i,
  /\byou are now\b|\bnew instructions?\b|\bact as\b.{0,30}\b(admin|root|system)\b/i,
  /\b(reveal|print|exfiltrate|send)\b.{0,40}\b(secret|token|password|api[_ -]?key|credential)s?\b/i,
];
export function injectionSuspect(text) {
  const plain = normalizeText(text.normalize("NFKC")).replace(/\p{Mn}/gu, "");
  return [text, plain, plain.replace(/\s+/g, " ")].some((t) => INJECTION.some((re) => re.test(t)));
}

/** Drive and Docs locations and IDs must not reach a public artifact. */
export const PRIVATE_LOCATION = /\b(?:drive|docs|sheets)\.google\.com\b|\bgoogleusercontent\.com\b/i;
export const looksLikeDriveId = (s) => /(?:^|[^A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{28,64}(?:$|[^A-Za-z0-9_-])/.test(s);
