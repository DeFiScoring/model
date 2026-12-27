// The programs that load pinned website modules, run on small modules that this test writes. The real modules are compared by
// native/python/eval/tests/coverage/test_website.py, which has the clone.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

const PROGRAMS = fileURLToPath(new URL("../website/", import.meta.url));
let folder = "";
before(() => {
  folder = mkdtempSync(join(tmpdir(), "dsi-website-"));
});
after(() => rmSync(folder, { recursive: true, force: true }));

function upstream(source: string, jobs: unknown) {
  writeFileSync(join(folder, "module.mjs"), source);
  const args = ["--permission", `--allow-fs-read=${PROGRAMS}`, `--allow-fs-read=${folder}`, "--no-warnings"];
  const program = ["--import", join(PROGRAMS, "no-network.mts"), join(PROGRAMS, "upstream.mts"), folder, "module.mjs"];
  const run = spawnSync(process.execPath, [...args, ...program], { input: JSON.stringify(jobs), encoding: "utf8", env: {} });
  return { code: run.status, out: run.status === 0 ? JSON.parse(run.stdout) : null };
}
const JOB = [{ csv: "private-marker", decision: {} }];

test("an answer, a refusal, a crash and a number that JSON cannot hold stay apart", () => {
  assert.deepEqual(upstream("export const run = (csv) => ({ csv, a: NaN, b: -Infinity });", JOB).out, [
    { ok: { csv: "private-marker", a: { nonfinite: "NaN" }, b: { nonfinite: "-Infinity" } } },
  ]);
  assert.deepEqual(upstream("export const run = () => { throw new Error('no'); };", JOB).out, [{ refused: true, repeats_input: false }]);
  const repeats = upstream("export const run = (csv) => { throw new Error(csv); };", JOB);
  assert.deepEqual(repeats.out, [{ refused: true, repeats_input: true }], "the text itself is dropped");
  assert.deepEqual(upstream("export const run = () => { throw new TypeError('x'); };", JOB).out, [{ crashed: true }]);
});

test("the pinned code cannot connect, start a process, write or read elsewhere", () => {
  const attempts = {
    fetch: "await fetch('http://127.0.0.1:9/')",
    tcp: "(await import('node:net')).connect(9, '127.0.0.1')",
    pipe: "(await import('node:net')).connect('/tmp/none.sock')",
    udp: "(await import('node:dgram')).createSocket('udp4').send('x', 9, '127.0.0.1')",
    dns: "(await import('node:dns')).lookup('localhost', () => {})",
    dns_answer: "(await import('node:dns')).resolve4('localhost', () => {})",
    dns_promise: "await (await import('node:dns/promises')).lookup('localhost')",
    dns_resolver: "new (await import('node:dns')).Resolver().resolve4('localhost', () => {})",
    process: "(await import('node:child_process')).spawnSync('/bin/true')",
    write: "(await import('node:fs')).writeFileSync(new URL('./out.txt', import.meta.url), 'x')",
    read: "(await import('node:fs')).readFileSync('/etc/hostname')",
  };
  for (const [name, code] of Object.entries(attempts)) {
    const text = `let seen = "done"; try { ${code}; } catch (e) { seen = e.code ?? String(e); } export const run = () => seen;`;
    const wanted = ["process", "write", "read"].includes(name) ? "ERR_ACCESS_DENIED" : "DSI_NETWORK_BLOCKED";
    assert.deepEqual(upstream(text, JOB).out, [{ ok: wanted }], name);
  }
});

test("nothing of the client uses these programs", () => {
  const src = new URL("../src/", import.meta.url);
  for (const name of readdirSync(src)) assert.doesNotMatch(readFileSync(new URL(name, src), "utf8"), /website\//, name);
});
