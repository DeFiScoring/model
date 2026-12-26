import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { gate } from "../../benchmarks/hardware/cli.mjs";
import { inventory } from "../../benchmarks/hardware/inventory.mjs";
import { measure } from "../../benchmarks/hardware/runtime.mjs";
import { checkCandidate, fit, footprint, loadCandidates, loadHosts, RESOURCES, HOST_RESOURCES, STATES } from "../../benchmarks/hardware/manifest.mjs";
import { plan, refusals, runTrial, seal, table, withReviews } from "../../benchmarks/hardware/trials.mjs";
import { digest, sha256 } from "../../src/lib/canonical.mjs";
import { tempDir } from "../support/repo.mjs";

const est = (v) => ({ v, state: "estimated", how: "assumption" });
const H = "a".repeat(64);
const model = (o = {}) => ({
  id: "synthetic", feasibility_only: false, upstream: { repo: "example/m", revision: "b".repeat(40) }, files: [{ path: "m", size_bytes: 1, sha256: H }], tokenizer_sha256: H, template_sha256: H,
  licence: { spdx: "MIT", obligations: "notice", reviewed: true }, parameters: { total: est(16e9), active: est(16e9) }, quant: { label: "q4", nominal_bits: 4 },
  weights_bytes: est(8e9), kv_bytes_per_token: est(100_000), max_context_tokens: est(100_000), runtimes: { "llama.cpp": "source" }, ...o,
});
const host = (bytes, o = {}) => ({ id: "h", machine: "machine.h", kind: "discrete", memory_bytes: est(bytes), usable_fraction: est(1), ...o });
const load = { context_tokens: 10_000, requests: 1 };
// 8e9 weights + 1e9 KV + (1e9 + 0.4e9) overhead
const EXACT = 10_400_000_000;

test("every committed resource is measured, estimated or unknown, and none claims a measurement", () => {
  const c = loadCandidates().candidates, h = loadHosts().hosts;
  for (const x of c) for (const k of RESOURCES) assert.ok(STATES.includes(x[k].state) && x[k].state !== "measured", `${x.id}.${k}`);
  for (const x of h) for (const k of HOST_RESOURCES) assert.notEqual(x[k].state, "measured", `${x.id}.${k}`);
  assert.ok(c.every((x) => x.licence.reviewed === false));
});

test("a measurement needs a receipt and an estimate cannot carry one", () => {
  assert.deepEqual(checkCandidate(model()), []);
  assert.equal(checkCandidate(model({ weights_bytes: { v: 8e9, state: "measured" } })).length, 1);
  assert.equal(checkCandidate(model({ weights_bytes: { ...est(8e9), receipt_digest: H } })).length, 1);
  assert.equal(checkCandidate(model({ weights_bytes: { v: 8e9, state: "unknown" } })).length, 1);
  assert.equal(checkCandidate(model({ weights_bytes: { v: 8e9, state: "estimated", how: "guess" } })).length, 1);
});

test("an exact fit is accepted and one byte less is refused", () => {
  assert.equal(footprint(model(), load).total_bytes, EXACT);
  assert.deepEqual([fit(model(), host(EXACT), load).fits, fit(model(), host(EXACT), load).headroom_bytes], [true, 0]);
  assert.deepEqual([fit(model(), host(EXACT - 1), load).fits, fit(model(), host(EXACT - 1), load).reason], [false, "over_budget"]);
  assert.equal(footprint(model(), { ...load, requests: 2 }).total_bytes, EXACT + 1e9);
});

test("sizing from active parameters and pooling separate machines are refused", () => {
  const moe = { parameters: { total: est(35e9), active: est(3e9) } };
  assert.equal(footprint(model({ ...moe, weights_bytes: est(1.7e9) }), load).reason, "sized_from_active_parameters");
  assert.equal(footprint(model({ ...moe, weights_bytes: est(20e9) }), load).ok, true);
  // An unknown total cannot be checked, so it is no fit either.
  assert.deepEqual(fit(model({ parameters: { total: { v: null, state: "unknown" }, active: est(3e9) }, weights_bytes: est(1.7e9) }), host(64e9), load), { fits: false, reason: "total_parameters_unknown" });
  assert.equal(fit(model(), [host(6e9), host(6e9)], load).reason, "independent_machines_cannot_pool");
});

test("unknown memory or cache size never becomes a fit", () => {
  const unknown = { v: null, state: "unknown" };
  assert.equal(fit(model(), host(1, { memory_bytes: unknown }), load).fits, null);
  assert.equal(fit(model({ kv_bytes_per_token: unknown }), host(1e12), load).reason, "kv_unknown");
  assert.equal(fit(model({ kv_bytes_per_token: unknown }), host(1e9), load).fits, false);
  assert.equal(fit(model({ weights_bytes: unknown }), host(1e12), load).reason, "weights_unknown");
  assert.equal(fit(model({ max_context_tokens: est(100) }), host(1e12), load).reason, "context_over_model_limit");
  assert.throws(() => footprint(model(), { context_tokens: 0, requests: 1 }), { code: "bad_workload" });
});

test("a trial is refused for incomplete terms, absent telemetry or too little headroom", () => {
  const all = { runtime: "llama.cpp", telemetry: ["peak_memory", "swap", "energy"] };
  assert.deepEqual(refusals(model(), host(EXACT), load, all), []);
  const one = (c, h = host(EXACT), o = all) => refusals(c, h, load, o);
  assert.deepEqual(one(model({ licence: { spdx: "MIT", obligations: "x", reviewed: false } })), ["terms_incomplete"]);
  assert.deepEqual(one(model({ upstream: { revision: null } })), ["revision_unknown"]);
  assert.deepEqual(one(model({ files: [] })), ["weights_digest_unknown"]);
  assert.deepEqual(one(model({ template_sha256: null })), ["template_or_tokenizer_unknown"]);
  assert.deepEqual(one(model(), host(1e9)), ["headroom_over_budget"]);
  assert.deepEqual(one(model(), host(EXACT, { kind: "hosted" })), ["hosted_transfer_not_approved"]);
  assert.deepEqual(one(model(), host(EXACT), { ...all, telemetry: ["peak_memory", "swap"] }), ["telemetry_absent_energy"]);
  assert.deepEqual(one(model(), host(EXACT), { ...all, telemetry: ["peak_memory", "swap"], accept_unknown: ["energy"] }), []);
  assert.deepEqual(one(model(), host(EXACT), { ...all, runtime: "vllm" }), ["runtime_support_unknown"]);
});

test("no committed trial is ready, and the trial command refuses a real candidate", () => {
  const rows = plan(loadCandidates().candidates, loadHosts().hosts);
  assert.ok(rows.length > 0 && rows.every((r) => r.status === "refused" && r.refusals.includes("terms_incomplete")));
  assert.ok(gate({ candidate: "qwen3.8-27b-q4", host: "mac-mini-m5-pro-64", ...load, target: { dialect: "llama.cpp" } }).length > 0);
  assert.deepEqual(gate({ candidate: "none", host: "none" }), ["unknown_candidate_or_host"]);
});

test("proposed, measured and synthetic rows cannot share a table", () => {
  const measured = seal({ kind: "measured", synthetic: false, host: "h", identity: { weights_sha256: H, runtime_sha256: H } });
  assert.equal(table("measured", [measured]).rows.length, 1);
  assert.throws(() => table("measured", [measured, { kind: "proposed" }]), { code: "proposed_and_measured_rows_mixed" });
  assert.throws(() => table("proposed", [measured]), { code: "proposed_and_measured_rows_mixed" });
  assert.throws(() => table("measured", [seal({ ...measured, synthetic: true })]), { code: "synthetic_row_in_measured_table" });
  assert.throws(() => table("measured", [{ ...measured, host: "other" }]), { code: "measured_row_without_identity" });
  assert.throws(() => table("measured", [seal({ ...measured, identity: {} })]), { code: "measured_row_without_identity" });
});

test("a failed load, wrong weights, a missing energy meter and zero accepted tasks stay visible", async (t) => {
  const root = tempDir(t), script = "#!/bin/sh\nexit 3\n";
  writeFileSync(path.join(root, "server"), script, { mode: 0o700 });
  writeFileSync(path.join(root, "m"), "w");
  const target = { dialect: "llama.cpp", binary: path.join(root, "server"), binary_sha256: sha256(script), model_root: root, model_file: "m", weights_sha256: sha256("w"), alias: "m", socket: path.join(root, "s.sock") };
  const o = { host: "h", context_tokens: 100, requests: 1, synthetic: true };
  const row = await runTrial({ ...o, target });
  assert.deepEqual([row.outcome, row.error, row.energy_wh, row.peak_bytes, row.warm], ["load_failed", "backend_unavailable", null, null, null]);
  assert.equal((await runTrial({ ...o, target: { ...target, weights_sha256: H } })).error, "weights_digest_mismatch");
  assert.equal(withReviews({ ...row, energy_wh: 5 }, 0).energy_per_accepted_wh, null);
  assert.equal(withReviews({ ...row, energy_wh: 5 }, 2).energy_per_accepted_wh, 2.5);
  assert.equal(withReviews(row, 2).energy_per_accepted_wh, null);
});

test("GGUF files are planned for llama.cpp only, and split files are refused", () => {
  const gguf = (n) => model({ files: Array.from({ length: n }, (_, i) => ({ path: `m-${i}.gguf`, size_bytes: 1, sha256: H })), runtimes: { "llama.cpp": "source", vllm: "source" } });
  const why = (c, runtime) => refusals(c, host(EXACT), { context_tokens: 8192, requests: 1 }, { runtime, telemetry: ["peak_memory", "swap", "energy"] });
  assert.deepEqual(why(gguf(1), "llama.cpp"), []);
  assert.deepEqual(why(gguf(1), "vllm"), ["weights_format_mismatch"]);
  assert.deepEqual(why(gguf(2), "llama.cpp"), ["split_weights_not_supported"]);
});

test("a sliding-window cache is a fixed cost for each request", () => {
  const w = { context_tokens: 1000, requests: 2 }, plain = footprint(model(), w), sliding = footprint(model({ kv_fixed_bytes_per_request: est(5e6) }), w);
  assert.equal(sliding.kv_bytes - plain.kv_bytes, 1e7);
});

test("every shortlisted file has a pinned digest and a size that adds up, and none is approved", () => {
  for (const c of loadCandidates().candidates.filter((x) => !x.feasibility_only)) {
    assert.equal(c.files.reduce((n, f) => n + f.size_bytes, 0), c.weights_bytes.v, c.id);
    assert.ok(c.files.every((f) => /^[0-9a-f]{64}$/.test(f.sha256) && /^[0-9a-f]{40}$/.test(f.revision)), c.id);
    assert.equal(c.licence.reviewed, false);
  }
});

test("the inventory shows a runtime and a model file without approving them or printing their folder", async (t) => {
  const bin = tempDir(t), weights = tempDir(t);
  writeFileSync(path.join(bin, "llama-server"), "#!/bin/sh\necho 'version: 7' >&2\n", { mode: 0o700 });
  writeFileSync(path.join(weights, "a.gguf"), "w"); writeFileSync(path.join(weights, "notes.txt"), "w");
  const known = { id: "one", licence: { reviewed: false }, files: [{ sha256: sha256("w") }] };
  const r = await inventory({ model_dirs: [weights], env: { PATH: bin }, candidates: [known] });
  assert.deepEqual(r.runtimes.map((x) => [x.name, x.installed, x.version ?? null]), [["llama-server", true, "version: 7"], ["mlx_lm.server", false, null], ["vllm", false, null], ["ollama", false, null]]);
  assert.deepEqual(r.models, [{ file: "a.gguf", size_bytes: 1, sha256: sha256("w"), candidate: "one", approved: false }]);
  assert.ok(!JSON.stringify(r).includes(weights));
});

test("the runtime bench takes synthetic weights only, and its committed result claims no task success", async () => {
  await assert.rejects(measure({ models: [] }), { code: "synthetic_weights_only" });
  const { digest: d, ...row } = JSON.parse(readFileSync(new URL("../../benchmarks/hardware/runtime-synthetic.v1.json", import.meta.url), "utf8"));
  assert.equal(digest(row), d);
  assert.deepEqual([row.synthetic, row.weights, row.task_success, row.cost_per_correct_task, row.energy_wh, row.same_token_budget.quality], [true, "random", null, null, null, null]);
});

test("a part of the cache or a context limit that nobody knows is never a fit", () => {
  const none = { v: null, state: "unknown" }, w = { context_tokens: 100, requests: 1 };
  assert.equal(fit(model(), host(1e12), w).fits, true);
  assert.deepEqual([fit(model({ kv_fixed_bytes_per_request: none }), host(1e12), w).fits, fit(model({ kv_fixed_bytes_per_request: none }), host(1e12), w).reason], [null, "kv_unknown"]);
  assert.deepEqual([fit(model({ max_context_tokens: none }), host(1e12), w).fits, fit(model({ max_context_tokens: none }), host(1e12), w).reason], [null, "context_limit_unknown"]);
});
