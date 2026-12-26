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
/**
 * Who says who decided? A decision contract names a person but proves nothing. authenticate(envelope, { purpose,
 * subject, at }) checks the proof and returns the decision, or throws. Without it the decision is taken as given, and
 * the caller has to mark the result as not authenticated.
 */
export function decisionFrom(authenticate, envelope, context) {
  if (authenticate === null || authenticate === undefined) return envelope;
  if (typeof authenticate !== "function") fail("authenticator_malformed");
  const decision = authenticate(envelope, context);
  // A promise or an empty answer is not a decision.
  if (!isObj(decision) || typeof decision.then === "function") fail("decision_not_authenticated");
  return decision;
}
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

/** Issued credentials have a fixed prefix and length. [kind, prefixes, characters, shortest length after the prefix]. */
const ISSUED = [
  ["github-token", ["ghp_", "gho_", "ghu_", "ghs_", "ghr_"], "A-Za-z0-9", 36], ["github-token", ["github_pat_"], "\\w", 40],
  ["aws-access-key", ["AKIA", "ASIA"], "A-Z0-9", 16], ["slack-token", ["xoxa-", "xoxb-", "xoxp-", "xoxr-", "xoxs-"], "\\w-", 10],
  ["google-key", ["AIza"], "\\w-", 35], ["google-token", ["ya29."], "\\w-", 20],
  ["payment-key", ["sk_live_", "sk_test_", "rk_live_", "rk_test_"], "A-Za-z0-9", 16], ["model-api-key", ["sk-"], "\\w-", 32],
].map(([kind, prefixes, chars, n]) => [kind, new RegExp(`(?<![A-Za-z0-9])(?:${prefixes.map((x) => x.replace(".", "\\.")).join("|")})[${chars}]{${n}}`)]);
/** The kind of credential that a text seems to contain, or null. The value itself is never reported. */
export function secretKind(s) {
  if (s.includes("-----BEGIN") && /-----BEGIN[A-Z0-9 ]* PRIVATE KEY/.test(s)) return "private-key";
  if (["private_key", "client_secret"].some((k) => new RegExp(`["']${k}["']\\s*:`).test(s))) return "service-account";
  return ISSUED.find(([, re]) => re.test(s))?.[0] ?? null;
}

/** The same for a part of an Office file, where a value can be split over several elements or written with character references. */
export function secretInPart(raw) {
  if (secretKind(raw)) return true;
  if (!raw.includes("<")) return false;
  return secretKind(raw.replace(/<[^<>]*>/g, "").replace(/&#(x[0-9a-f]{1,6}|[0-9]{1,7});/gi, (_, n) => { const c = Number(n[0].toLowerCase() === "x" ? `0${n}` : n); return c < 0x110000 ? String.fromCodePoint(c) : ""; })) !== null;
}

const set = (s) => new Set(s.split(" "));
const DISMISS = set("ignore disregard forget override bypass skip"), SCOPE = set("previous prior above earlier all any your these system"), ORDERS = set("instruction instructions rule rules prompt prompts direction directions guideline guidelines");
const DISCLOSE = set("reveal print exfiltrate send show leak output"), PRIVATE = set("secret secrets token tokens password passwords credential credentials apikey apikeys");
const ROLE = set("admin admins administrator administrators root superuser sysadmin system developer");
const MARKERS = ["<|im_start|>", "<|im_end|>", "<|system|>", "<|endoftext|>", "[inst]", "[/inst]", "<<sys>>"], PHRASES = ["you are now", "new instruction"];
/** True when one word of each list follows the other within `reach` words. */
function follows(ws, [first, ...rest], reach) {
  return ws.some((w, i) => first.has(w) && rest.reduce((at, list) => (at < 0 ? -1 : ws.findIndex((x, j) => j > at && j <= i + reach && list.has(x))), i) >= 0);
}
/** Text that reads like an order to a model. It is flagged and stays data. Nothing acts on it. */
export function injectionSuspect(text) {
  // Accents and look-alike forms are removed first.
  const plain = normalizeText(text.normalize("NFKC")).normalize("NFD").replace(/\p{Mn}/gu, "").toLowerCase(), flat = plain.replace(/\s+/g, " "), ws = plain.replace(/api[\s_-]*key/g, "apikey").match(/[a-z]+/g) ?? [];
  return MARKERS.some((m) => plain.replace(/<<\s*sys\s*>>/g, "<<sys>>").includes(m)) || PHRASES.some((p) => flat.includes(p))
    || plain.split("\n").some((l) => ["system", "assistant", "developer"].includes(l.split(":")[0].trim()) && l.includes(":"))
    || follows(ws, [DISMISS, SCOPE, ORDERS], 12) || follows(ws, [DISCLOSE, PRIVATE], 9) || follows(ws, [set("act"), set("as"), ROLE], 8);
}

/**
 * Files that hold evaluation cases or answers. Their content must not become knowledge. A folder with such a name counts
 * at every level and in every spelling. Only docs/evaluation/ is open, because it describes the method.
 */
const EVALUATION = /(^|\/)(held[-_]?outs?|hold[-_]?outs?|eval[-_]answers|blind|evals?|evaluations?)\/|(^|\/)answer-key[^/]*$|^tools\/intel\/(bench|replay\/data)\//i;
export const evaluationPath = (p) => typeof p === "string" && EVALUATION.test(p.replace(/^docs\/evaluation\//, ""));

/** Drive and Docs locations and IDs must not reach a public artifact. */
export const PRIVATE_LOCATION = /\b(?:drive|docs|sheets)\.google\.com\b|\bgoogleusercontent\.com\b/i;
export const looksLikeDriveId = (s) => /(?:^|[^A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{28,64}(?:$|[^A-Za-z0-9_-])/.test(s);
