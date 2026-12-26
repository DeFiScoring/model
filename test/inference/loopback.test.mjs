import test from "node:test";
import assert from "node:assert/strict";
import { createLoopbackProvider, parseEndpoint } from "../../src/inference/providers/loopback.mjs";
import { newScope, runInScope } from "../../src/inference/scope.mjs";
import { createEmbedder } from "../../src/inference/embedder.mjs";
import { ask, fakeServer, rig, say, sse, task } from "./support.mjs";

const model = { id: "tiny", context_tokens: 4096, max_output_tokens: 1024 };
const call = (o = {}) => ({ model: "tiny", messages: [{ role: "user", content: "hi" }], max_output_tokens: 20, temperature: 0, ...o });
const provider = (endpoint, dialect = "llama.cpp", o = {}) => createLoopbackProvider({ id: "local", dialect, endpoint, model: { ...model, ...o } });
const codeOf = (p) => p.then(() => "ok", (e) => e.code);

test("only a Unix socket or a literal loopback address is an endpoint", () => {
  assert.deepEqual(parseEndpoint("http://127.0.0.1:8080"), { host: "127.0.0.1", port: 8080 });
  assert.equal(parseEndpoint("http://[::1]:8080").host, "::1");
  assert.equal(parseEndpoint("unix:/run/dsi/m.sock").socketPath, "/run/dsi/m.sock");
  for (const bad of ["http://localhost:8080", "https://127.0.0.1:1", "http://127.0.0.1", "http://10.0.0.1:80", "http://a@127.0.0.1:80", "http://127.0.0.1:80/v1", "unix:rel.sock", "unix:/a", "", null, "http://example.com:80"]) {
    assert.throws(() => parseEndpoint(bad), { code: "remote_denied" }, String(bad));
  }
});

test("each dialect sends what its server understands", async (t) => {
  const s = await fakeServer(t, (r, res) => sse(res, say("hey", { model: r.body.model })));
  assert.deepEqual(await provider(s.endpoint).generate(call({ seed: 7, stop: ["END"] })), { text: "hey", finish_reason: "stop", usage: { prompt_tokens: 5, output_tokens: 3 } });
  await provider(s.endpoint, "mlx-lm").generate(call());
  await provider(s.endpoint, "vllm", { wire_id: "org/tiny" }).generate(call());
  const [a, b, c] = s.seen.map((x) => x.body);
  assert.equal(a.max_tokens, 20); assert.equal(a.cache_prompt, false); assert.equal(a.seed, 7);
  assert.equal(b.model, "default_model", "an MLX server would otherwise load whatever is named");
  assert.equal(b.max_completion_tokens, 20);
  assert.equal(c.model, "org/tiny");
  for (const x of [a, b, c]) assert.ok(!("tools" in x) && x.stream_options.include_usage);
});

test("a stream split at any byte decodes to the same text", async (t) => {
  const raw = Buffer.from(say("zażółć ✓").map((c) => `data: ${typeof c === "string" ? c : JSON.stringify(c)}\r\n\r\n`).join(""));
  const s = await fakeServer(t, async (r, res) => { for (const b of raw) { res.write(Buffer.from([b])); if (b % 16 === 0) await new Promise(setImmediate); } res.end(); });
  assert.equal((await provider(s.endpoint).generate(call())).text, "zażółć ✓");
});

test("backend faults become typed errors", async (t) => {
  let reply;
  const s = await fakeServer(t, (r, res) => reply(res));
  const status = (code, body) => (res) => { res.statusCode = code; res.setHeader("location", "http://example.com/"); res.end(JSON.stringify(body)); };
  const cases = [
    [status(400, { error: { type: "exceed_context_size_error" } }), "context_exceeded"],
    [status(503, {}), "backend_unavailable"], [status(500, {}), "backend_error"], [status(302, {}), "backend_error"],
    [(res) => sse(res, ["{bad"]), "malformed_output"],
    [(res) => sse(res, say("x").slice(0, 2)), "backend_error"],
    [(res) => sse(res, say("x", { usage: null })), "usage_missing"],
    [(res) => sse(res, say("x", { usage: { prompt_tokens: 5, completion_tokens: null } })), "usage_missing"],
    [(res) => sse(res, say("x", { model: "other" })), "backend_identity_mismatch"],
    [(res) => sse(res, say("x", { finish: "content_filter" })), "refused_by_model"],
    [(res) => sse(res, say("x", { finish: "length" })), "context_exceeded"],
    [(res) => sse(res, [{ error: { code: 500, message: "boom" } }]), "backend_error"],
    [(res) => res.destroy(), "backend_error"],
    [(res) => { res.write(`data: ${JSON.stringify(say("x")[1])}\n\n`); setTimeout(() => res.destroy(), 20); }, "backend_error"],
  ];
  for (const [r, code] of cases) { reply = r; assert.equal(await codeOf(provider(s.endpoint).generate(call())), code); }
  assert.equal(await codeOf(provider("unix:/nonexistent/m.sock").generate(call())), "backend_unavailable");
});

test("a tool call from the model stays an inert proposal", async (t) => {
  const s = await fakeServer(t, (r, res) => sse(res, [
    { model: "tiny", choices: [{ delta: { tool_calls: [{ index: 0, function: { name: "run_shell", arguments: '{"cmd":' } }] } }] },
    { model: "tiny", choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: '"id"}' } }] } }] },
    { model: "tiny", choices: [{ delta: {}, finish_reason: "tool_calls" }] }, { model: "tiny", choices: [], usage: { prompt_tokens: 1, completion_tokens: 1 } }, "[DONE]"]));
  const { gateway } = rig({ provider: provider(s.endpoint) });
  const r = await gateway.submit(task(), ask());
  assert.equal(r.error.code, "empty_output");
  assert.deepEqual(r.tool_proposals, [{ name: "run_shell", arguments: '{"cmd":"id"}', executable: false }]);
});

test("cancellation closes the connection to the backend", async (t) => {
  const s = await fakeServer(t, (r, res) => { res.setHeader("content-type", "text/event-stream"); res.write(`data: ${JSON.stringify(say("a")[1])}\n\n`); });
  const { gateway, meter } = rig({ provider: provider(s.endpoint) });
  const c = new AbortController();
  const p = gateway.submit(task(), ask(), { signal: c.signal });
  while (!s.seen.some((r) => r.body)) await new Promise((r) => setTimeout(r, 5));
  c.abort();
  assert.equal((await p).error.code, "cancelled");
  await gateway.idle();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(s.seen.find((r) => r.body).closed, true);
  assert.equal(meter.snapshot().pools.inference.used_bytes, 0);
});

test("a schema reaches llama.cpp as a constraint and MLX output is checked afterwards", async (t) => {
  const s = await fakeServer(t, (r, res) => sse(res, say(r.body.response_format ? '{"n":1}' : '```json\n{"n":1}\n```', { model: "tiny" })));
  const schema = { type: "object", required: ["n"], properties: { n: { type: "integer" } } };
  const a = await rig({ provider: provider(s.endpoint) }).gateway.submit(task(), ask("x", { schema }));
  const b = await rig({ provider: provider(s.endpoint, "mlx-lm") }).gateway.submit(task(), ask("x", { schema }));
  assert.deepEqual([a.json, a.structured_mode, b.json, b.structured_mode], [{ n: 1 }, "backend-constrained", { n: 1 }, "checked-after"]);
  assert.deepEqual(s.seen.find((r) => r.body).body.response_format.json_schema.schema, schema);
});

test("embeddings keep input order and must have one shape", async (t) => {
  let rows = [{ index: 1, embedding: [3, 4] }, { index: 0, embedding: [1, 2] }];
  const s = await fakeServer(t, (r, res) => res.end(JSON.stringify({ data: rows, usage: { prompt_tokens: 4 } })));
  const { gateway } = rig({ provider: provider(s.endpoint, "llama.cpp", { embeddings: true }) });
  const e = createEmbedder({ gateway, task: task(), model_id: "tiny", version: "1", model_digest: "1".repeat(64), dim: 2 });
  assert.deepEqual((await e.embed(["a", "b"])).map((v) => [...v]), [[1, 2], [3, 4]]);
  rows = [{ index: 0, embedding: [1, 2] }, { index: 1, embedding: [1] }];
  await assert.rejects(e.embed(["a", "b"]), { code: "malformed_output" });
  rows = [{ index: 0, embedding: [1, 2, 3] }];
  await assert.rejects(e.embed(["a"]), { code: "embedding_dimension_changed" });
  assert.equal(createEmbedder({ gateway, task: task(), model_id: "tiny", version: "1", model_digest: "1".repeat(64), dim: 2, query_prefix: "Query: " }).query_prefix, "Query: ");
  const before = s.seen.length;
  await assert.rejects(e.embed(["a"], { signal: AbortSignal.abort() }));
  assert.equal(s.seen.length, before, "a cancelled call sends nothing");
  assert.throws(() => createEmbedder({ gateway, model_id: "tiny" }), { code: "embedder_digest_required" });
  assert.equal((await rig({ provider: provider(s.endpoint) }).gateway.embed(task(), { model_id: "tiny", texts: ["a"] })).error.code, "capability_unsupported");
});

test("the side channel belongs to one call", async (t) => {
  const s = await fakeServer(t, (r, res) => sse(res, say(r.body.messages[0].content)));
  const p = provider(s.endpoint);
  const scopes = [newScope(), newScope()];
  await Promise.all(scopes.map((x, i) => runInScope(x, () => p.generate(call({ messages: [{ role: "user", content: `m${i}` }] })))));
  for (const x of scopes) assert.equal(x.evidence.tokens_out, 3);
  assert.notEqual(scopes[0].evidence, scopes[1].evidence);
});
