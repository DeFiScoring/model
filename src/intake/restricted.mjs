// Restricted parser process (#7). The child has no file-system write, no
// child processes, workers or addons, may read only this repository's parser
// code, gets an empty environment, a heap cap and a deadline. Node 22 cannot
// deny sockets, so this is containment for a dependency-free parser and not a
// qualified sandbox: PDF and any third-party parser stay refused until the isolation work in #14 is qualified.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const reads = [path.join(here, "*"), path.join(here, "..", "lib", "*"), path.join(here, "..", "..", "contracts", "exit-codes.v1.json")];
export const RESTRICTED = Object.freeze({ timeout_ms: 60_000, heap_mb: 512, max_output_bytes: 256 * 1024 * 1024 });

export function parseRestricted({ name, bytes, limits }, opts = {}) {
  const o = { ...RESTRICTED, ...opts };
  const head = Buffer.from(JSON.stringify({ name, limits }));
  const len = Buffer.alloc(4); len.writeUInt32BE(head.length);
  const r = spawnSync(process.execPath, ["--permission", ...reads.map((d) => `--allow-fs-read=${d}`), `--max-old-space-size=${o.heap_mb}`, "--no-warnings", path.join(here, "parse-worker.mjs")], {
    input: Buffer.concat([len, head, bytes]), env: {}, cwd: here, timeout: o.timeout_ms, killSignal: "SIGKILL", maxBuffer: o.max_output_bytes, windowsHide: true,
  });
  if (r.error?.code === "ETIMEDOUT") return { ok: false, code: "parser_timeout" };
  if (r.error || r.status !== 0) return { ok: false, code: "parser_crashed" };
  try { return JSON.parse(r.stdout.toString("utf8")); } catch { return { ok: false, code: "parser_crashed" }; }
}
