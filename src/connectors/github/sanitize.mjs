// Text from GitHub is written by anyone. It leaves here bounded, printable, without secrets and marked as data.
// Each pattern must take linear time, because anyone can send text that almost matches. So a pattern starts at
// a fixed word or at the first character of a run, never at every character of a run. A length limit on an open
// prefix is not a fix: a longer name would then hide its secret from the pattern.
const SIGNED = /(?:sig|signature|token|key)=[^\s]|x-amz-/i;
const SECRETS = [
  ["private_key", /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g],
  ["token", /(?<![A-Za-z0-9])(?:gh[opsur]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|eyJ[\w-]{8,}(?:\.[\w-]*)*)/g],
  ["authorization", /\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*[:=]\s*[^\n]+/gi],
  ["credential", /(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)["']?\s*[:=]\s*["']?[^\s"',;]{6,}/gi],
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
const HIDDEN = /[\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]|[\u{e0000}-\u{e007f}]/gu;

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
  strip("html_comment", /<!--[\s\S]*?(?:-->|$)/g, "");
  // Taking a comment out can join the parts of another one. Nothing after that point is trusted.
  const joined = text.indexOf("<!--");
  if (joined >= 0) text = text.slice(0, joined);
  for (const [name, re, to = `[${name}]`] of SECRETS) strip(name, re, to);
  const points = [...text.trim()];
  const truncated = joined >= 0 || points.length > max || value.length > Math.max(max * 8, 65536);
  return { text: points.slice(0, max).join(""), redactions: [...redactions].sort(), truncated };
}

/**
 * A repository path without hidden characters and secrets. Each segment is cleaned alone, so the directory stays right.
 * `altered` tells the caller that the real path differs, so a comparison with it proves nothing.
 */
export function cleanPath(value) {
  const path = value.split("/").map((part) => {
    let text = part.replace(ANSI, "").replace(HIDDEN, "").replace(CONTROL, "");
    for (const [name, re, to = `[${name}]`] of SECRETS) if (["token", "credential", "hex_key"].includes(name)) text = text.replace(re, to);
    return text;
  }).join("/");
  return { path, altered: path !== value };
}

/** One line of sanitized text for a title, a name or a label. */
export const line = (value, max = 200) => sanitize(typeof value === "string" ? value.replace(/\s+/g, " ") : value, max).text;
