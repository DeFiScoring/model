// A stable name for a failure. Equal fingerprints mean equal symptoms and not equal causes.
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { normalizeText, secretKind } from "../intake/kit.mjs";

/** Removes what differs between two runs of one failure: paths, times, addresses, hashes, numbers and durations. */
export function normalizeMessage(text) {
  return normalizeText(text).split("\n")[0].slice(0, 2000)
    .replace(/\u001b?\[[0-9;]*m/g, "").replace(/\b\d{4}-\d{2}-\d{2}T[\d:.]+Z?\b/g, "<time>").replace(/\b0x[0-9a-f]+\b/gi, "<hex>").replace(/\b[0-9a-f]{16,}\b/gi, "<hash>")
    .replace(/(?:file:\/\/)?(?:[A-Za-z]:)?(?:[\\/][\w.@+-]+)+/g, (p) => `<path>/${p.split(/[\\/]/).at(-1)}`).replace(/:\d+(?::\d+)?\b/g, ":<line>").replace(/\b\d+(?:\.\d+)?/g, "<n>").replace(/\s+/g, " ").trim();
}
/** failure: { test, error, message, frames: [{ file, name }] }. Line numbers are left out, because unrelated edits move them. */
export function fingerprint({ test, error, message, frames = [] }) {
  if (![test, error, message].every((x) => typeof x === "string" && x) || !Array.isArray(frames)) fail("usage", "failure_malformed");
  if (secretKind(message)) fail("refused", "secret_like_value");
  const signature = { test, error, message: normalizeMessage(message), frames: frames.slice(0, 3).map((f) => `${f.file.split(/[\\/]/).at(-1)}#${f.name}`) };
  return { id: digest({ schema: "dsi.failure-fingerprint.v1", ...signature }), signature };
}
