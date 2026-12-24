// Text from GitHub is written by anyone. It leaves here bounded, printable, without secrets and marked as data.
const SECRETS = [
  ["private_key", /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g],
  ["token", /\b(?:gh[opsur]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*)/g],
  ["authorization", /\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*[:=]\s*[^\n]+/gi],
  ["credential", /\b[\w-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)["']?\s*[:=]\s*["']?[^\s"',;]{6,}/gi],
  ["url_credentials", /\b[a-z][a-z0-9+.-]*:\/\/[^\s/@]+@[^\s]+/gi],
  ["signed_url", /\bhttps?:\/\/[^\s?]+\?[^\s]*(?:sig|signature|token|x-amz-[\w-]+|key)=[^\s]+/gi],
  ["drive_link", /\bhttps?:\/\/(?:drive|docs)\.google\.com\/[^\s)>\]]*/gi],
  ["hex_key", /\b(?:0x)?[0-9a-fA-F]{64}\b/g],
  ["email", /\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b/g],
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
  for (const [name, re] of SECRETS) strip(name, re, `[${name}]`);
  strip("html_comment", /<!--[\s\S]*?(?:-->|$)/g, "");
  const points = [...text.trim()];
  const truncated = points.length > max || value.length > Math.max(max * 8, 65536);
  return { text: points.slice(0, max).join(""), redactions: [...redactions].sort(), truncated };
}

/** One line of sanitized text for a title, a name or a label. */
export const line = (value, max = 200) => sanitize(typeof value === "string" ? value.replace(/\s+/g, " ") : value, max).text;
