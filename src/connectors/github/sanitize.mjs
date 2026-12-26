// Text from GitHub is written by anyone. It leaves here bounded, printable, without secrets and marked as data.
// Each pattern must take linear time, because anyone can send text that almost matches. So a pattern starts at
// a fixed word or at the first character of a run, never at every character of a run. A length limit on an open
// prefix is not a fix: a longer name would then hide its secret from the pattern.
const SIGNED = /(?:sig|signature|token|key)=[^\s]|x-amz-/i;
// Ordinary names such as "pypi-setup-guide-2026": words and short numbers, and at least one word. This looks at the whole match afterwards, because a look ahead from every start is not linear.
const WORDS = /^(?:sk|xapp|glpat|pypi)(?:[-_]+(?:[a-z]+|v?\d{1,4}))*[-_]*$/, WORD = /[-_][a-z]{3}/;
const SECRETS = [
  ["private_key", /-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)/g],
  ["token", /(?<![A-Za-z0-9])(?:gh[opsur]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,}|xapp-[\w-]{10,}|glpat-[\w-]{16,}|npm_[A-Za-z0-9]{30,}|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}|ya29\.[\w-]{20,}|GOCSPX-[\w-]{16,}|glrt-[\w-]{16,}|SG\.[\w-]{16,}\.[\w-]{16,}|hf_[A-Za-z0-9]{20,}|pypi-[\w-]{20,}|dop_v1_[A-Za-z0-9]{20,}|whsec_[A-Za-z0-9+/=]{16,}|shp(?:at|ss|ca)_[A-Za-z0-9]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|eyJ[\w-]{8,}(?:\.[\w-]*)*)/g, (m) => (WORDS.test(m) && WORD.test(m) ? m : "[token]")],
  ["token", /(?<![A-Za-z0-9])\d{8,10}:[\w-]{35}(?![\w-])/g],
  ["token", /(?<![\w-])[MNO][\w-]{22,27}\.[\w-]{6}\.[\w-]{27,45}(?![\w-])/g],
  // A name and a password in base64. Words such as "Basic configuration" have no colon inside.
  ["authorization", /\bbasic[ \t]+[A-Za-z0-9+/]{8,1000}={0,2}/gi, (m) => (Buffer.from(m.replace(/^basic[ \t]+/i, ""), "base64").toString("latin1").match(/^[\x20-\x7e]+:[\x20-\x7e]*$/) ? "[authorization]" : m)],
  // In a sentence only a value with a digit counts, so "the password is required" stays.
  ["credential", /\b(?:password|passphrase|secret|token|api key|access key|private key)[ \t]+(?:is|was)[ \t]*:?[ \t]*["'`]?(?=[^\s"'`]{0,200}\d)[^\s"'`]{6,}/gi],
  ["bearer", /\bbearer[ \t]+(?=[A-Za-z._~+/-]{0,200}\d)[A-Za-z0-9._~+/-]{16,}=*/gi],
  ["webhook", /https?:\/\/hooks\.slack\.com\/(?:services|workflows|triggers)\/[^\s)>\]]*/gi],
  ["authorization", /\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*[:=]\s*[^\n]+/gi],
  ["credential", /(?:password|passwd|passphrase|\bpwd|secret|token|api[_-]?key|access[_-]?key|account[_-]?key|private[_-]?key)["']?\s*[:=]\s*["']?(?!(?:string|number|boolean|required|optional|undefined|null)\b|\.{0,2}\/)[^\s"',;]{6,}/gi],
  ["url_credentials", /(?<![a-z0-9+.-])[a-z0-9+.-]+:\/\/[^\s/@]+@[^\s]+/gi],
  ["signed_url", /https?:\/\/[^\s]+/gi, (url) => { const q = url.indexOf("?"); return q > 0 && SIGNED.test(url.slice(q)) ? "[signed_url]" : url; }],
  ["drive_link", /\bhttps?:\/\/(?:drive|docs)\.google\.com\/[^\s)>\]]*/gi],
  ["hex_key", /\b(?:0x)?[0-9a-fA-F]{64}\b/g],
  ["email", /(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g],
  ["home_path", /(?:\/(?:home|Users)\/|[A-Za-z]:\\Users\\)[^\s:"']+/g],
];
 
const ANSI = /\u001b(?:\[[0-?]*[ -/]*[@-~]|\][^\u0007\u001b]*(?:\u0007|\u001b\\)?|[@-Z\\-_])/g;
const CONTROL = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/g;
 
// Invisible and direction-changing characters can hide text from the person who reviews it.
const HIDDEN = /[\u00ad\u061c\u115f\u1160\u180e\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\u3164\ufeff\uffa0\ufff9-\ufffb]|\u034f|\u17b4|\u17b5|[\u180b-\u180d]|\u180f|(?<!\p{Extended_Pictographic}|[0-9#*](?=\ufe0f\u20e3))[\ufe00-\ufe0f]|(?<!\p{Extended_Pictographic}(?:\ufe0f|\p{Emoji_Modifier})?)\u200d|\u200d(?!\p{Extended_Pictographic})|(?<!\p{Script=Arabic})\u200c|\u200c(?!\p{Script=Arabic})|\u2800|[\u{e0000}-\u{e007f}]|[\u{e0100}-\u{e01ef}]/gu;
/** True when a comment opens inside a code span. GitHub shows that text and what follows it. */
const inCode = (text) => { let fence = null; return text.split("\n").some((l) => { const f = /^[ \t>]{0,12}(`{3,}|~{3,})/.exec(l)?.[1]; if (f && !fence) fence = f; else if (f && f[0] === fence[0] && f.length >= fence.length) fence = null; if (l.includes("<!--") && (fence || /^(?: {4}|\t)/.test(l) || l.includes("\\<!--") || l.includes("``"))) return true; let ticks = 0; const parts = l.split("<!--"); return parts.slice(0, -1).some((x) => { ticks += x.split("`").length - 1; return ticks % 2 === 1; }); }); };

/** The same for a code span over several lines of one paragraph, and for an attribute or a link in angle brackets. */
// A link or a link definition: its address, and its title in quotes or brackets, also with a line break before it. Each part ends at a mark or has a limit.
const LINKED = /\](?:\(|:)[ \t\n]{0,20}(?:[^\s()<][^\s()]{0,2000}?<!--|(?:<[^<>\n]{0,2000}>|[^\s<][^\s]{0,2000})[ \t\n]{1,20}(?:"(?:[^"\\]|\\[^])*?<!--|'(?:[^'\\]|\\[^])*?<!--|\((?:[^()\\]|\\[^])*?<!--))/;
const inSpan = (text) => /<[a-z][^<>]*<!--/i.test(text) || /<[a-z][^<>]{0,500}?=[ \t]{0,5}(?:"[^"]*<!--|'[^']*<!--)/i.test(text) || LINKED.test(text) || text.split(/\n[ \t]*\n/).some((p) => { const last = p.lastIndexOf("`"); let ticks = 0, at = 0; return p.split("<!--").slice(0, -1).some((x) => { ticks += x.split("`").length - 1; at += x.length + 4; return ticks % 2 === 1 && last >= at; }); });

/** @returns {{ text: string, redactions: string[], truncated: boolean }} */
export function sanitize(value, max = 500) {
  if (typeof value !== "string") return { text: "", redactions: [], truncated: false };
  // Bound the work first. Text past this point is never used.
  let text = value.slice(0, Math.max(max * 8, 65536));
  const redactions = new Set();
  const strip = (name, re, to) => { const next = text.replace(re, to); if (next !== text) redactions.add(name); text = next; };
  text = text.normalize("NFC").replace(/\r\n?/g, "\n");
  strip("ansi", ANSI, "");
  strip("hidden_characters", HIDDEN, "");
  strip("control_characters", CONTROL, "");
  // Before the secrets, because a comment inside a word would hide the word from the patterns.
  // GitHub shows a comment that stands in a code span, and one that nobody closed can be a part of the text. Then something is missing here.
  const shown = inCode(text) || inSpan(text) || text.lastIndexOf("<!--") > text.lastIndexOf("-->");
  // A second start inside a comment means that the first one may have been shown text, for example in a code span over two lines or in an attribute.
  const twice = [...text.matchAll(/<!--([\s\S]*?)(?:-->|$)/g)].some((m) => m[1].includes("<!--"));
  strip("html_comment", /<!--[\s\S]*?(?:-->|$)/g, "");
  // Taking a comment out can join the parts of another one. Nothing after that point is trusted.
  const joined = text.indexOf("<!--");
  if (joined >= 0) text = text.slice(0, joined);
  for (const [name, re, to = `[${name}]`] of SECRETS) strip(name, re, to);
  const points = [...text.trim()];
  const truncated = joined >= 0 || shown || twice || points.length > max || value.length > Math.max(max * 8, 65536);
  return { text: points.slice(0, max).join(""), redactions: [...redactions].sort(), truncated };
}

/**
 * A repository path without hidden characters and secrets. Each segment is cleaned alone, so the directory stays right.
 * `altered` tells the caller that the real path differs, so a comparison with it proves nothing.
 */
export function cleanPath(value) {
  const path = value.split("/").map((part) => {
    let text = part.replace(ANSI, "").replace(HIDDEN, "").replace(CONTROL, "");
    for (const [name, re, to = `[${name}]`] of SECRETS) if (["token", "credential"].includes(name)) text = text.replace(re, to);
    return text;
  }).join("/");
  return { path, altered: path !== value };
}

/** One line of sanitized text for a title, a name or a label. */
export const line = (value, max = 200) => sanitize(typeof value === "string" ? value.replace(/\s+/g, " ") : value, max).text;
