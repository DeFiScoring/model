// Checks a local backend against its manifest before use (#10). Matching digests show which model
// ran, not how well it works, so the qualification is always "unqualified".
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { assertContract } from "../contracts/index.mjs";
import { digest, sha256 } from "../lib/canonical.mjs";
import { checkHealth, getJson } from "./providers/loopback.mjs";

export const PREFLIGHT_SCHEMA = "dsi.backend-preflight.v1";
const HEX64 = /^[0-9a-f]{64}$/;

export async function sha256File(file) {
  const h = createHash("sha256");
  for await (const c of fs.createReadStream(file)) h.update(c);
  return h.digest("hex");
}
/* A model file must be a regular file inside model_root, with no symlink out. */
export function resolveInside(root, rel) {
  if (typeof rel !== "string" || path.isAbsolute(rel) || rel.split(/[\\/]/).includes("..")) return null;
  try {
    const base = fs.realpathSync(root), f = fs.realpathSync(path.join(base, rel));
    return f.startsWith(base + path.sep) && fs.statSync(f).isFile() ? f : null;
  } catch { return null; }
}

/* expected: { model_id, files:[{ path, size_bytes, sha256 }], runtime:{ name, build }, runtime_binary?:{ path, sha256 },
 *             template_sha256, context_tokens, parallel, required_bytes }
 * budget_bytes: what this machine may use, from the website hardware budget. */
export async function preflight({ dialect, endpoint, model_root, expected, budget_bytes, signal }) {
  const checks = [];
  const add = (name, state, detail) => checks.push({ name, state, ...(detail ? { detail } : {}) });   // pass | fail | unknown
  const real = [];
  for (const f of expected.files ?? []) {
    const abs = resolveInside(model_root, f.path);
    if (!abs) { add("weights_path", "fail"); continue; }
    real.push(abs);
    if (!Number.isSafeInteger(f.size_bytes) || !HEX64.test(f.sha256 ?? "")) { add("weights_digest", "unknown", "manifest has no digest"); continue; }
    if (fs.statSync(abs).size !== f.size_bytes) add("weights_digest", "fail", "size");
    else add("weights_digest", (await sha256File(abs)) === f.sha256 ? "pass" : "fail");
  }
  if (!expected.files?.length) add("weights_path", "unknown", "no files listed");
  if (HEX64.test(expected.runtime_binary?.sha256 ?? "")) add("runtime_binary", (await sha256File(expected.runtime_binary.path).catch(() => null)) === expected.runtime_binary.sha256 ? "pass" : "fail");
  else add("runtime_binary", "unknown");
  add("memory_budget", !Number.isSafeInteger(expected.required_bytes) || !Number.isSafeInteger(budget_bytes) ? "unknown" : expected.required_bytes <= budget_bytes ? "pass" : "fail");

  if (dialect === "llama.cpp") {
    let p = null;
    try { p = await getJson(endpoint, "/props", { signal }); } catch (e) { add("backend_reachable", "fail", e.code); }
    if (p) {
      add("backend_reachable", "pass");
      add("runtime_build", !expected.runtime?.build ? "unknown" : p.build_info === expected.runtime.build ? "pass" : "fail");
      let served = null; try { served = fs.realpathSync(p.model_path); } catch { /* not a local path */ }
      add("served_weights", served && real.includes(served) ? "pass" : "fail");
      const t = typeof p.chat_template === "string" ? sha256(p.chat_template) : null;
      add("chat_template", !HEX64.test(expected.template_sha256 ?? "") ? "unknown" : t === expected.template_sha256 ? "pass" : "fail");
      /* llama-server --fit can shrink the context to make a model load. */
      add("context_size", !Number.isSafeInteger(expected.context_tokens) ? "unknown" : p.default_generation_settings?.n_ctx === expected.context_tokens ? "pass" : "fail");
      add("parallel_slots", !Number.isSafeInteger(expected.parallel) ? "unknown" : p.total_slots === expected.parallel ? "pass" : "fail");
    }
  } else {
    try { await checkHealth(endpoint, { signal }); add("backend_reachable", "pass"); } catch (e) { add("backend_reachable", "fail", e.code); }
    /* mlx_lm.server and vLLM report neither build, template nor context size. */
    add("parallel_slots", "unknown", "not reported by this server");
    for (const n of ["runtime_build", "served_weights", "chat_template", "context_size"]) add(n, "unknown", "not reported by this server");
  }
  const failed = checks.filter((c) => c.state === "fail").map((c) => c.name), unknown = checks.filter((c) => c.state === "unknown").map((c) => c.name);
  return Object.freeze({
    schema: PREFLIGHT_SCHEMA, model_id: expected.model_id, dialect, checks, usable: failed.length === 0 && checks.some((c) => c.name === "backend_reachable" && c.state === "pass"),
    identity: failed.length ? "mismatch" : unknown.length ? "incomplete" : "verified", failed: [...new Set(failed)], unknown: [...new Set(unknown)], qualification: "unqualified",
  });
}

/** The preflight as a shared Receipt v1. An unknown check is "not_run", so the result cannot be "passed". */
export function smokeReceipt(result, { id, task_id, repo, base_sha, author, verifier, environment, started_at, finished_at }) {
  const rank = { fail: 2, unknown: 1, pass: 0 };
  const worst = new Map();
  for (const c of result.checks) if (!worst.has(c.name) || rank[c.state] > rank[worst.get(c.name)]) worst.set(c.name, c.state);
  const outcome = { pass: "passed", fail: "failed", unknown: "not_run" };
  const checks = [...worst].map(([name, state]) => ({ id: `check.${name.replaceAll("_", "-")}`, argv: null, required: true, outcome: outcome[state], exit_code: null, output_digest: null }));
  const counts = { passed: 0, failed: 0, skipped: 0, not_run: 0 };
  for (const c of checks) counts[c.outcome]++;
  return assertContract("receipt", {
    schema: "dsi.receipt.v1", id, task_id, subject: { kind: "task", digest: digest({ model_id: result.model_id, dialect: result.dialect }) }, repo, base_sha, author, verifier,
    independent: false, checks, counts, result: counts.failed ? "failed" : counts.not_run ? "incomplete" : "passed",
    input_digests: [], output_digests: [digest(result)], environment, limitations: ["Identity and capacity checks only. The model is unqualified."], started_at, finished_at,
  });
}
