// Earlier failures and what happened to them. A match is a hint for a person or a tool, never a patch to apply.
import { appendFileSync, readFileSync } from "node:fs";
import path from "node:path";
import { compare, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

const OUTCOMES = new Set(["verified", "rejected", "abstained", "stopped", "revoked"]);
const words = (s) => new Set(`${s.file} ${s.test} ${s.at ?? ""} ${s.code ?? ""} ${s.message}`.toLowerCase().match(/[a-z_$][\w$]{2,}/g) ?? []);
const fileOf = (dir) => path.join(dir, "failures.jsonl");

export function remember(dir, { signature, classification, outcome, files = [], patch_digest = null, method = null, base_sha, at }) {
  if (!OUTCOMES.has(outcome)) fail("usage", "bad_outcome");
  const row = { signature, classification, outcome, files, patch_digest, method, base_sha, at };
  appendFileSync(fileOf(dir), `${JSON.stringify({ digest: digest(row), row })}\n`, { mode: 0o600 });
  return digest(row);
}

/** Records that still match their digest. A damaged line is counted and never used. */
export function recall(dir) {
  let text;
  try { text = readFileSync(fileOf(dir), "utf8"); } catch (e) { if (e.code === "ENOENT") return { rows: [], damaged: 0 }; throw e; }
  const rows = [];
  let damaged = 0;
  for (const l of text.split("\n").filter(Boolean)) {
    try { const x = JSON.parse(l); if (digest(x.row) !== x.digest) throw new Error("digest"); rows.push(x.row); } catch { damaged++; }
  }
  return { rows, damaged };
}

/** Similar failures, exact signatures first. A revoked patch hides every record of that patch. */
export function similar(dir, signature, { limit = 5, minimum = 0.4 } = {}) {
  const { rows, damaged } = recall(dir);
  const revoked = new Set(rows.filter((r) => r.outcome === "revoked").map((r) => r.patch_digest));
  const a = words(signature);
  const hits = rows.filter((r) => r.outcome !== "revoked" && !(r.patch_digest && revoked.has(r.patch_digest))).map((r) => {
    if (r.signature.digest === signature.digest) return { similarity: 1, exact: true, ...r };
    const b = words(r.signature);
    const both = [...a].filter((w) => b.has(w)).length;
    return { similarity: Math.round((both / (a.size + b.size - both || 1)) * 1e4) / 1e4, exact: false, ...r };
  }).filter((h) => h.similarity >= minimum);
  hits.sort((x, y) => y.similarity - x.similarity || compare(y.at, x.at));
  return { hits: hits.slice(0, limit), damaged };
}
