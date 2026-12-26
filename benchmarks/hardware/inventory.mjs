// What this machine has: processor, memory, accelerators, installed runtimes and model files (#6).
// It reads and runs version commands only. It downloads nothing, and a file that it finds is not approved by being found.
import { execFileSync, spawnSync } from "node:child_process";
import { accessSync, constants, existsSync, readFileSync, readdirSync, realpathSync, statSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { sha256File } from "../../src/inference/preflight.mjs";
import { loadCandidates } from "./manifest.mjs";

const RUNTIMES = ["llama-server", "mlx_lm.server", "vllm", "ollama"];
const first = (s) => (s ?? "").split("\n").map((x) => x.trim()).find(Boolean)?.slice(0, 200) ?? null;
const run = (file, args) => { try { return execFileSync(file, args, { encoding: "utf8", timeout: 10_000, stdio: ["ignore", "pipe", "pipe"] }); } catch { return null; } };
/** llama-server writes its version to the error stream. */
const both = (file, args) => { const r = spawnSync(file, args, { encoding: "utf8", timeout: 10_000 }); return `${r.stdout ?? ""}\n${r.stderr ?? ""}`; };
const which = (name, dirs) => { for (const d of dirs) { const f = path.join(d, name); try { accessSync(f, constants.X_OK); if (statSync(f).isFile()) return realpathSync(f); } catch { /* not here */ } } return null; };

function memoryLimit() {
  for (const f of ["/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"]) { try { const n = Number(readFileSync(f, "utf8")); if (Number.isFinite(n) && n < os.totalmem()) return n; } catch { /* no such limit */ } }
  return null;
}
function files(dir, depth = 3) {
  let out = [];
  try { for (const e of readdirSync(dir, { withFileTypes: true })) { const p = path.join(dir, e.name); if (e.isDirectory() && depth > 0) out = out.concat(files(p, depth - 1)); else if (e.isFile() && /\.(gguf|safetensors)$/.test(e.name)) out.push(p); } } catch { /* unreadable */ }
  return out;
}

/** model_dirs: folders to look in for weights. Paths stay out of the result, only file names are shown. */
export async function inventory({ model_dirs = [], env = process.env, candidates = loadCandidates().candidates } = {}) {
  const dirs = (env.PATH ?? "").split(path.delimiter).filter(path.isAbsolute);
  const smi = which("nvidia-smi", dirs), flags = existsSync("/proc/cpuinfo") ? /^flags\s*:(.*)$/m.exec(readFileSync("/proc/cpuinfo", "utf8"))?.[1].split(" ") ?? [] : [];
  const known = new Map(candidates.flatMap((c) => c.files.filter((f) => f.sha256).map((f) => [f.sha256, { id: c.id, reviewed: c.licence.reviewed === true }])));
  const runtimes = [];
  for (const name of RUNTIMES) {
    const file = which(name, dirs);
    runtimes.push(file ? { name, installed: true, sha256: await sha256File(file), version: name === "llama-server" ? first(both(file, ["--version"])) : first(run(file, ["--version"])) } : { name, installed: false });
  }
  const models = [];
  for (const f of model_dirs.flatMap((d) => files(d))) {
    const sha256 = await sha256File(f), c = known.get(sha256);
    models.push({ file: path.basename(f), size_bytes: statSync(f).size, sha256, candidate: c?.id ?? null, approved: c?.reviewed === true });
  }
  return {
    schema: "dsi.inventory.v1",
    machine: { platform: os.platform(), arch: os.arch(), kernel: os.release(), cpu: os.cpus()[0]?.model.trim() ?? null, cpus: os.availableParallelism(), memory_bytes: os.totalmem(), memory_limit_bytes: memoryLimit(), cpu_features: ["avx2", "avx512f", "avx512_vnni", "avx512_bf16", "amx_int8", "amx_bf16"].filter((x) => flags.includes(x)) },
    // No tool found is not proof that there is no accelerator.
    accelerators: smi ? { state: "read", list: (run(smi, ["--query-gpu=name,memory.total", "--format=csv,noheader"]) ?? "").split("\n").filter(Boolean) } : { state: os.platform() === "darwin" ? "shared_with_processor" : "no_tool_found", list: [] },
    runtimes, models,
  };
}
