/* Starts a local model server bound to loopback, with the hub offline (#10).
 * The caller supplies a binary and weights already on disk; nothing here
 * downloads anything. */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { InferenceError } from "./errors.mjs";
import { checkHealth, parseEndpoint } from "./providers/loopback.mjs";
import { resolveInside, sha256File } from "./preflight.mjs";

const int = (n, lo, hi) => Number.isSafeInteger(n) && n >= lo && n <= hi;

export function sidecarArgs({ dialect, model_path, port, socket, alias, context_tokens, parallel = 1, extra = [] }) {
  if (!path.isAbsolute(model_path) || (socket ? !/^\/.{1,100}\.sock$/.test(socket) : !int(port, 1024, 65535)) || !int(context_tokens, 1, 10_000_000) || !int(parallel, 1, 64)) throw new InferenceError("invalid_request", "sidecar");
  if (extra.some((a) => !/^--(threads|n-gpu-layers|flash-attn|cache-type-k|cache-type-v|embeddings|reasoning|chat-template-args|kv-bits)(=[A-Za-z0-9._:{}",-]+)?$/.test(a))) throw new InferenceError("invalid_request", "sidecar option not allowed");
  const flat = extra.flatMap((a) => { const i = a.indexOf("="); return i < 0 ? [a] : [a.slice(0, i), a.slice(i + 1)]; });
  if (dialect === "llama.cpp") {
    /* --ctx-size is the total over all slots. --fit off: fail, do not shrink. */
    return ["--model", model_path, "--alias", alias, ...(socket ? ["--host", socket] : ["--host", "127.0.0.1", "--port", String(port)]), "--ctx-size", String(context_tokens * parallel),
      "--parallel", String(parallel), "--fit", "off", "--no-context-shift", "--no-ui", "--offline", "--jinja", "--no-slots", ...flat];
  }
  if (dialect === "mlx-lm" && !socket) {
    return ["-m", "mlx_lm.server", "--model", model_path, "--host", "127.0.0.1", "--port", String(port), "--decode-concurrency", String(parallel), "--prompt-concurrency", String(parallel), ...flat];
  }
  throw new InferenceError("invalid_request", "dialect has no sidecar");
}
/* Only what a server needs: no credentials, proxies or tokens are inherited. */
export function sidecarEnv(env = process.env) {
  const out = { HF_HUB_OFFLINE: "1", TRANSFORMERS_OFFLINE: "1", HF_HUB_DISABLE_TELEMETRY: "1", NO_PROXY: "*" };
  for (const k of ["PATH", "HOME", "TMPDIR", "LANG", "LD_LIBRARY_PATH"]) if (env[k]) out[k] = env[k];
  return out;
}

export async function startSidecar({ dialect, binary, binary_sha256, model_root, model_file, port, socket, alias, context_tokens, parallel, extra, startup_ms = 120_000, on_log = () => {} }) {
  /* spawn() would search PATH for a bare name, so the file that was hashed might not be the one that runs. */
  let program = null;
  try { if (path.isAbsolute(binary)) program = fs.realpathSync(binary); } catch { /* absent */ }
  if (!program || !/^[0-9a-f]{64}$/.test(binary_sha256 ?? "") || (await sha256File(program).catch(() => null)) !== binary_sha256) throw new InferenceError("backend_identity_mismatch", "runtime binary");
  const model_path = resolveInside(model_root, model_file);
  if (!model_path) throw new InferenceError("invalid_request", "model path");
  const endpoint = socket ? `unix:${socket}` : `http://127.0.0.1:${port}`;
  parseEndpoint(endpoint);
  /* Another process already answering here would be mistaken for ours. */
  if (await checkHealth(endpoint, { signal: AbortSignal.timeout(2000) }).then(() => true, (e) => e.code !== "backend_unavailable")) throw new InferenceError("backend_error", "endpoint in use");
  /* A stopped server leaves its socket file behind and the next one cannot bind to it. */
  if (socket && fs.lstatSync(socket, { throwIfNoEntry: false })?.isSocket()) fs.unlinkSync(socket);
  const t0 = performance.now();
  const child = spawn(program, sidecarArgs({ dialect, model_path, port, socket, alias, context_tokens, parallel, extra }), { env: sidecarEnv(), stdio: ["ignore", "pipe", "pipe"] });
  let exited = null;
  const exit = new Promise((r) => { child.once("exit", (c, s) => { exited = { code: c, signal: s }; r(exited); }); child.once("error", () => { exited = { code: null, signal: "spawn_error" }; r(exited); }); });
  child.stdout.on("data", on_log); child.stderr.on("data", on_log);
  async function stop({ grace_ms = 5000 } = {}) {
    if (exited) return exited;
    child.kill("SIGTERM");
    const t = setTimeout(() => child.kill("SIGKILL"), grace_ms);
    await exit; clearTimeout(t);
    return exited;
  }
  while (!exited) {
    const left = Math.max(1, startup_ms - (performance.now() - t0));
    if (await checkHealth(endpoint, { signal: AbortSignal.timeout(Math.ceil(Math.min(2000, left))) }).then(() => true, () => false)) return { endpoint, pid: child.pid, cold_load_ms: performance.now() - t0, stop, exited: () => exited, exit };
    if (performance.now() - t0 > startup_ms) { await stop(); throw new InferenceError("timeout", "startup"); }
    await new Promise((r) => setTimeout(r, 25));
  }
  throw new InferenceError("backend_unavailable", "exited during startup");
}
