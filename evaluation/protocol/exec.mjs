// Runs the tests of a repair case against a set of files, one child process
// per test so that module state and environment changes cannot leak.
//
// This is NOT a sandbox. The Node permission flag limits file access and child
// processes but not the network, and the tested code shares a process with its
// test. It is only for code that is already trusted: the suite's own files and
// reference patches. Anything a model wrote needs a qualified isolated runner
// (issue #14), which callers pass in; see evaluation/runner/.
import { spawn } from "node:child_process";
import { mkdtempSync, mkdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { availableParallelism, tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { randomUUID } from "node:crypto";

const SAFE_PATH = /^(?!.*(?:^|\/)\.{1,2}(?:\/|$))[A-Za-z0-9_][A-Za-z0-9_./-]*\.mjs$/;

/** Problems with a submitted file map: only existing case files, as plain text. */
export function fileMapProblems(caseFiles, files) {
  if (!files || typeof files !== "object" || Array.isArray(files) || !Object.keys(files).length) return ["files_missing"];
  const p = [];
  for (const [path, text] of Object.entries(files)) {
    if (!SAFE_PATH.test(path) || !Object.hasOwn(caseFiles, path)) p.push(`file_not_in_case:${path}`);
    if (typeof text !== "string" || text.length > 100_000) p.push(`file_invalid:${path}`);
  }
  return p;
}

function runOne(dir, name, source, timeoutMs) {
  const nonce = randomUUID(), entry = join(dir, `t-${nonce}.mjs`);
  writeFileSync(entry, `import assert from "node:assert/strict";\n${source.imports}\n${source.body}\nprocess.stdout.write("${nonce}");\n`);
  return new Promise((resolve) => {
    const child = spawn(process.execPath, ["--permission", `--allow-fs-read=${dir}/*`, "--no-warnings", entry], { cwd: dir, env: { TZ: "UTC" }, stdio: ["ignore", "pipe", "pipe"] });
    let out = "", err = "", timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill("SIGKILL"); }, timeoutMs);
    child.stdout.on("data", (d) => { if (out.length < 1e5) out += d; });
    child.stderr.on("data", (d) => { if (err.length < 1e4) err += d; });
    child.on("close", (code) => { clearTimeout(timer); resolve({ name, passed: !timedOut && code === 0 && out.endsWith(nonce), timedOut, detail: code === 0 ? "" : (/^\w*(?:Error|error)\b.*$/m.exec(err)?.[0] ?? "").slice(0, 200) }); });
  });
}

/** Returns { f2p: {name: bool}, p2p: {name: bool}, resolved, regressed, failures }. */
export async function runTrustedRepair(spec, files, { timeoutMs = 10_000 } = {}) {
  if (!Object.keys(spec.f2p ?? {}).length || !spec.p2p) throw new TypeError("a repair case needs at least one fail-to-pass test");
  const dir = realpathSync(mkdtempSync(join(tmpdir(), "dsi-repair-")));
  try {
    for (const [p, text] of Object.entries({ ...spec.files, ...files })) {
      if (!SAFE_PATH.test(p)) throw new Error(`unsafe path ${p}`);
      mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), text);
    }
    const jobs = ["f2p", "p2p"].flatMap((k) => Object.entries(spec[k]).map(([n, body]) => ({ k, n, body })));
    const out = { f2p: {}, p2p: {}, failures: [] };
    let i = 0;
    await Promise.all(Array.from({ length: Math.min(jobs.length, Math.max(2, availableParallelism())) }, async () => {
      while (i < jobs.length) {
        const j = jobs[i++], r = await runOne(dir, j.n, { imports: spec.imports, body: j.body }, timeoutMs);
        out[j.k][j.n] = r.passed;
        if (!r.passed) out.failures.push(`${j.k}:${j.n}${r.timedOut ? " (timeout)" : ""}${r.detail ? ` ${r.detail}` : ""}`);
      }
    }));
    out.failures.sort();
    out.regressed = Object.values(out.p2p).some((v) => !v);
    out.resolved = !out.regressed && Object.values(out.f2p).every(Boolean);
    return out;
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
