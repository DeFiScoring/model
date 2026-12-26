import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import { importGate, reviewSubject } from "../../src/compat/gate.mjs";
import { problems } from "../../src/contracts/index.mjs";
import { preflight, resolveInside, smokeReceipt } from "../../src/inference/preflight.mjs";
import { sidecarArgs, sidecarEnv, startSidecar } from "../../src/inference/sidecar.mjs";
import { schemaProblems, validateAgainst } from "../../src/inference/structured.mjs";
import { ENTRY_POINTS, loadUpstream } from "../../src/inference/upstream.mjs";
import { digest, sha256 } from "../../src/lib/canonical.mjs";
import { syntheticRepo, tempDir } from "../support/repo.mjs";
import { samples } from "../support/samples.mjs";
import { fakeServer } from "./support.mjs";

test("website modules load only when every imported file is approved", async (t) => {
  const r = syntheticRepo(t);
  const canary = path.join(r.dir, "ran");
  const main = ENTRY_POINTS.runtime, dep = "tools/intel/runtime/dep.mjs";
  const src = { [main]: `import { a } from "./dep.mjs";\nexport const value = a + 1;\n`, [dep]: `import fs from "node:fs"; fs.writeFileSync(${JSON.stringify(canary)}, "");\nexport const a = 1;\n` };
  const commit = r.commit(src);
  const artifacts = Object.fromEntries(Object.entries(src).map(([p, x]) => [p, { presence: "present", sha256: sha256(x), blob: r.git("rev-parse", `HEAD:${p}`) }]));
  const lock = { product: { commit }, artifacts };
  const approve = (p) => ({ path: p, sha256: artifacts[p].sha256, licence: "cleared", decision: { ...samples.decision, subject: { kind: "contract", digest: digest(reviewSubject(p, artifacts[p].sha256, "cleared")) } } });
  const o = { repo: r.dir, lock, at: "2026-01-02T00:00:00Z", driftedPaths: [] };
  await assert.rejects(loadUpstream(["runtime"], { ...o, reviews: { reviews: [] } }), { code: "upstream_import_refused" });
  await assert.rejects(loadUpstream(["runtime"], { ...o, reviews: { reviews: [approve(main)] } }), { code: "upstream_import_refused" });
  assert.equal(existsSync(canary), false);
  const reviews = { reviews: [approve(main), approve(dep)] }, refused = (driftedPaths, reason, p = main) => assert.rejects(loadUpstream(["runtime"], { ...o, reviews, driftedPaths }), (e) => e.code === "upstream_import_refused" && e.message.endsWith(`${p} ${reason}`));
  await refused(undefined, "drift_not_checked"); await refused(null, "drift_not_checked"); await refused([dep], "upstream_drift", dep);
  assert.equal(existsSync(canary), false, "nothing ran before the refusal");
  const ok = await loadUpstream(["runtime"], { ...o, reviews });
  t.after(() => rmSync(ok.root, { recursive: true, force: true }));
  assert.equal(ok.runtime.value, 2);
  assert.equal(ok.commit, commit);
  await assert.rejects(loadUpstream(["runtime"], { ...o, repo: undefined }), { code: "website_clone_required" });
});

test("the committed lock and reviews refuse both website entry points today", () => {
  const read = (f) => JSON.parse(readFileSync(new URL(`../../compat/${f}`, import.meta.url), "utf8"));
  const lock = read("website.lock.json"), reviews = read("reviews.v1.json");
  for (const p of Object.values(ENTRY_POINTS)) assert.deepEqual(importGate(lock, reviews, p, { at: "2026-12-24T00:00:00Z" }), { path: p, allowed: false, reason: "review_missing" });
});

test("a schema keyword that is not enforced is refused", () => {
  assert.deepEqual(schemaProblems({ type: "object", properties: { a: { type: "string", maxLength: 3 } } }), []);
  assert.equal(schemaProblems({ type: "string", pattern: "a" }).length, 1);
  assert.equal(schemaProblems({ type: "date" }).length, 1);
  assert.equal(schemaProblems([]).length, 1);
  assert.deepEqual(validateAgainst({ a: ["x", 1] }, { properties: { a: { items: { type: "string" } } } }), ["$.a[1]: expected string"]);
  assert.deepEqual(validateAgainst(1.5, { type: "integer" }), ["$: expected integer"]);
  assert.deepEqual([validateAgainst("😀😀", { maxLength: 2 }), validateAgainst("😀", { minLength: 2 })], [[], ["$: minLength"]], "characters are counted, not UTF-16 units");
  assert.deepEqual(validateAgainst("__proto__", { enum: ["a"] }), ["$: enum"]);
});

test("model files stay inside their root", (t) => {
  const root = tempDir(t), out = tempDir(t);
  writeFileSync(path.join(root, "m.gguf"), "w"); writeFileSync(path.join(out, "x"), "w");
  symlinkSync(path.join(out, "x"), path.join(root, "link.gguf"));
  assert.ok(resolveInside(root, "m.gguf"));
  for (const bad of ["../x", "/etc/passwd", "link.gguf", "none", ".", 3]) assert.equal(resolveInside(root, bad), null, String(bad));
});

test("preflight finds a wrong file, build, template or context, and never qualifies", async (t) => {
  const root = tempDir(t), file = path.join(root, "m.gguf");
  writeFileSync(file, "weights");
  const props = { build_info: "b1", model_path: file, chat_template: "T", default_generation_settings: { n_ctx: 2048 }, total_slots: 1 };
  let now = props;
  const s = await fakeServer(t, (r, res) => res.end(JSON.stringify(now)));
  const expected = { model_id: "tiny", files: [{ path: "m.gguf", size_bytes: 7, sha256: sha256("weights") }], runtime: { build: "b1" }, runtime_binary: { path: file, sha256: sha256("weights") }, template_sha256: sha256("T"), context_tokens: 2048, parallel: 1, required_bytes: 10 };
  const run = (o = {}, e = {}) => preflight({ dialect: "llama.cpp", endpoint: s.endpoint, model_root: root, expected: { ...expected, ...e }, budget_bytes: 100, ...o });
  const good = await run();
  assert.equal(good.identity, "verified"); assert.equal(good.usable, true); assert.equal(good.qualification, "unqualified");
  for (const [patch, name] of [[{ build_info: "b2" }, "runtime_build"], [{ chat_template: "U" }, "chat_template"], [{ default_generation_settings: { n_ctx: 1024 } }, "context_size"], [{ model_path: "/etc/hostname" }, "served_weights"], [{ total_slots: 4 }, "parallel_slots"]]) {
    now = { ...props, ...patch };
    const r = await run();
    assert.deepEqual([r.failed, r.usable, r.identity], [[name], false, "mismatch"]);
  }
  now = props;
  assert.deepEqual((await run({ budget_bytes: 5 })).failed, ["memory_budget"]);
  assert.deepEqual((await run({ budget_bytes: undefined })).unknown, ["memory_budget"]);
  assert.deepEqual((await run({}, { files: [{ path: "m.gguf", size_bytes: 7, sha256: sha256("other") }] })).failed, ["weights_digest"]);
  /* Nothing expected and nothing reported is not a match. */
  now = { build_info: "b1", model_path: file, chat_template: "T" };
  const gaps = await run({}, { context_tokens: undefined, parallel: undefined, runtime_binary: { path: "/no/such/binary", sha256: null }, template_sha256: "T" });
  assert.equal(gaps.identity, "incomplete");
  assert.deepEqual([...gaps.unknown].sort(), ["chat_template", "context_size", "parallel_slots", "runtime_binary"]);
  now = props;
  const vllm = await run({ dialect: "vllm" });
  assert.equal(vllm.usable, true); assert.equal(vllm.identity, "incomplete");
  assert.equal((await run({ endpoint: "unix:/nonexistent/x.sock" })).usable, false);

  const ctx = { id: "receipt.smoke", task_id: "task.smoke", repo: "example/synthetic", base_sha: "a".repeat(40), author: samples.receipt.author, verifier: samples.receipt.verifier, environment: samples.receipt.environment, started_at: "2026-01-01T00:00:00Z", finished_at: "2026-01-01T00:00:01Z" };
  assert.equal(smokeReceipt(good, ctx).result, "passed");
  assert.equal(smokeReceipt(vllm, ctx).result, "incomplete");
  assert.deepEqual(problems("receipt", smokeReceipt(vllm, ctx)), []);
});

test("a sidecar is offline, bound to loopback and started only from the expected binary", async (t) => {
  const a = sidecarArgs({ dialect: "llama.cpp", model_path: "/m/x.gguf", port: 9000, alias: "tiny", context_tokens: 8192, parallel: 2, extra: ["--threads=4"] });
  assert.equal(a[a.indexOf("--host") + 1], "127.0.0.1");
  assert.equal(a[a.indexOf("--ctx-size") + 1], "16384");
  // Without this the server keeps gigabytes of earlier prompts outside the reservation.
  assert.equal(a[a.indexOf("--cache-ram") + 1], "0"); assert.equal(a[a.indexOf("--batch-size") + 1], "512");
  assert.ok(a.includes("--offline") && a[a.indexOf("--fit") + 1] === "off");
  assert.equal(sidecarArgs({ dialect: "llama.cpp", model_path: "/m/x", socket: "/s/a.sock", alias: "t", context_tokens: 1 }).includes("--port"), false);
  const bad = (o) => assert.throws(() => sidecarArgs({ dialect: "llama.cpp", model_path: "/m/x", port: 9000, alias: "t", context_tokens: 1, ...o }), { code: "invalid_request" });
  bad({ extra: ["--host=0.0.0.0"] }); bad({ extra: ["--threads=4 --host x"] }); bad({ model_path: "org/model" }); bad({ dialect: "vllm" }); bad({ port: 80 }); bad({ prompt_cache_mb: -1 }); bad({ batch_tokens: 1e9 }); bad({ extra: ["--cache-ram=8192"] });
  const env = sidecarEnv({ PATH: "/bin", HF_TOKEN: "x", HTTPS_PROXY: "y" });
  assert.equal(env.HF_HUB_OFFLINE, "1"); assert.ok(!("HF_TOKEN" in env) && !("HTTPS_PROXY" in env));
  const root = tempDir(t); writeFileSync(path.join(root, "m"), "w");
  const base = { dialect: "llama.cpp", binary: process.execPath, model_root: root, model_file: "m", socket: path.join(root, "s.sock"), alias: "t", context_tokens: 1 };
  await assert.rejects(startSidecar({ ...base, binary_sha256: "0".repeat(64) }), { code: "backend_identity_mismatch" });
  writeFileSync(path.join(root, "bin"), "#!/bin/sh\nexit 3\n", { mode: 0o700 });
  await assert.rejects(startSidecar({ ...base, binary: path.join(root, "bin"), binary_sha256: sha256("#!/bin/sh\nexit 3\n") }), { code: "backend_unavailable" });
  /* A bare name would be hashed here and then looked up in PATH. */
  for (const binary of ["sh", "./sh"]) await assert.rejects(startSidecar({ ...base, binary, binary_sha256: sha256(readFileSync("/bin/sh")) }), { code: "backend_identity_mismatch" });
  const hang = `#!${process.execPath}\nconst a = process.argv; require("http").createServer(() => {}).listen(a[a.indexOf("--host") + 1]);\n`;
  writeFileSync(path.join(root, "hang"), hang, { mode: 0o700 });
  await assert.rejects(startSidecar({ ...base, binary: path.join(root, "hang"), binary_sha256: sha256(hang), startup_ms: 600 }), { code: "timeout" });
});

test("a server does not outlive a process that ends with an error", async (t) => {
  const root = tempDir(t), sock = path.join(root, "s.sock"), pidFile = path.join(root, "pid");
  const server = `#!${process.execPath}\nconst a = process.argv; require("fs").writeFileSync(${JSON.stringify(pidFile)}, String(process.pid)); require("http").createServer((q, r) => r.end()).listen(a[a.indexOf("--host") + 1]);\n`;
  writeFileSync(path.join(root, "m"), "w"); writeFileSync(path.join(root, "server"), server, { mode: 0o700 });
  const target = { dialect: "llama.cpp", binary: path.join(root, "server"), binary_sha256: sha256(server), model_root: root, model_file: "m", socket: sock, alias: "t", context_tokens: 1 };
  const code = `import { startSidecar } from ${JSON.stringify(new URL("../../src/inference/sidecar.mjs", import.meta.url).href)}; await startSidecar(${JSON.stringify(target)}); throw new Error("x");`;
  const r = spawnSync(process.execPath, ["--input-type=module", "-e", code], { encoding: "utf8", timeout: 20_000 });
  assert.equal(r.status, 1);
  const pid = Number(readFileSync(pidFile, "utf8"));
  const gone = () => { try { process.kill(pid, 0); return false; } catch { return true; } };
  for (let i = 0; i < 100 && !gone(); i++) await new Promise((x) => setTimeout(x, 20));
  assert.ok(gone());
});
