/* Loopback provider for llama.cpp `llama-server`, `mlx_lm.server` and vLLM (#10).
 *
 * All three speak POST /v1/chat/completions with server-sent events. The
 * dialect records where they differ. Checked against the sources of
 * llama.cpp (vendored in llama-cpp-python 0.3.38) and mlx-lm 0.32.2.
 *
 * - The connection goes only to a Unix socket or a literal 127.0.0.1 or [::1]; no DNS, proxy or
 *   redirect is followed. "localhost" is refused, because a hosts file can
 *   point it elsewhere.
 * - No `tools` are sent. A tool call that appears anyway is recorded as an
 *   inert proposal and never executed.
 * - Missing token counts are a failure, never an estimate.
 */
import http from "node:http";
import { InferenceError } from "../errors.mjs";
import { RUNTIME_CONTRACT } from "../ports.mjs";
import { emit, note, currentScope } from "../scope.mjs";

export const DIALECTS = Object.freeze({
  /* mlx_lm.server loads, and may download, whatever model the request names.
   * Only the reserved name "default_model" keeps the model given at start. */
  "mlx-lm": Object.freeze({ wire_model: "default_model", reports_model: false, features: ["chat", "streaming", "stop-sequences"], max_tokens: "max_completion_tokens" }),
  "llama.cpp": Object.freeze({ wire_model: null, reports_model: true, features: ["chat", "streaming", "stop-sequences", "json-output", "seed-determinism"], max_tokens: "max_tokens" }),
  vllm: Object.freeze({ wire_model: null, reports_model: true, features: ["chat", "streaming", "stop-sequences", "json-output"], max_tokens: "max_tokens" }),
});
const count = (n) => Number.isSafeInteger(n) && n >= 0;
const MAX_CONTROL_BYTES = 4 * 1024 * 1024;

export function parseEndpoint(endpoint) {
  const sock = /^unix:(\/[^\0?#]{1,100}\.sock)$/.exec(typeof endpoint === "string" ? endpoint : "");
  if (sock) return { socketPath: sock[1], host: "localhost" };
  let u;
  try { u = new URL(endpoint); } catch { throw new InferenceError("remote_denied", "endpoint is not a URL"); }
  if (u.protocol !== "http:" || !["127.0.0.1", "[::1]"].includes(u.hostname) || !u.port || u.username || u.password || (u.pathname !== "/" && u.pathname !== "") || u.search) {
    throw new InferenceError("remote_denied", "endpoint must be unix:/path.sock, http://127.0.0.1:<port> or http://[::1]:<port>");
  }
  return { host: u.hostname.replace(/[[\]]/g, ""), port: Number(u.port) };
}

function request(target, { method = "GET", path, body, signal, onResponse }) {
  return new Promise((resolve, reject) => {
    const payload = body === undefined ? undefined : Buffer.from(JSON.stringify(body));
    const req = http.request({
      ...target, method, path, agent: false, signal,
      headers: { accept: "application/json, text/event-stream", ...(payload ? { "content-type": "application/json", "content-length": payload.length } : {}) },
    });
    req.on("response", (res) => onResponse(res).then(resolve, (e) => {
      res.destroy();
      // A server that dies while it answers breaks the stream with a socket error, not with one of ours.
      reject(e instanceof InferenceError ? e : new InferenceError(signal?.aborted ? "cancelled" : "backend_error", "stream broke"));
    }));
    req.on("error", (e) => reject(signal?.aborted ? new InferenceError("cancelled") : new InferenceError(["ECONNREFUSED", "ENOENT"].includes(e.code) ? "backend_unavailable" : "backend_error", e.code)));
    req.end(payload);
  });
}
async function readAll(res, cap = MAX_CONTROL_BYTES) {
  const parts = []; let n = 0;
  for await (const c of res) { n += c.length; if (n > cap) throw new InferenceError("malformed_output", "response too large"); parts.push(c); }
  return Buffer.concat(parts).toString("utf8");
}
function httpFailure(status, text) {
  let type = "";
  try { type = JSON.parse(text)?.error?.type ?? ""; } catch { /* body is not needed */ }
  if (type === "exceed_context_size_error") return new InferenceError("context_exceeded", "backend");
  if (status === 503) return new InferenceError("backend_unavailable", "loading");
  if (status >= 300 && status < 400) return new InferenceError("backend_error", "redirect refused");
  return new InferenceError("backend_error", `http ${status}`);
}
/** True when the server is up. vLLM answers /health with an empty body, so only the status is read. */
export async function checkHealth(endpoint, { signal } = {}) {
  return request(parseEndpoint(endpoint), { path: "/health", signal, onResponse: async (res) => {
    const text = await readAll(res);
    if (res.statusCode !== 200) throw httpFailure(res.statusCode, text);
    return true;
  } });
}
export async function getJson(endpoint, path, { signal } = {}) {
  return request(parseEndpoint(endpoint), { path, signal, onResponse: async (res) => {
    const text = await readAll(res);
    if (res.statusCode !== 200) throw httpFailure(res.statusCode, text);
    try { return JSON.parse(text); } catch { throw new InferenceError("malformed_output", "control response is not JSON"); }
  } });
}

/* Server-sent events: yields each `data:` payload. */
async function* events(res, cap) {
  let buf = "", n = 0;
  const dec = new TextDecoder("utf-8", { fatal: true });
  for await (const c of res) {
    n += c.length;
    if (n > cap) throw new InferenceError("malformed_output", "stream too large");
    try { buf += dec.decode(c, { stream: true }); } catch { throw new InferenceError("malformed_output", "stream is not UTF-8"); }
    buf = buf.replace(/\r\n/g, "\n");
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const data = block.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
      if (data) yield data;
    }
  }
}

/* model: { id, context_tokens, max_output_tokens, wire_id?, embeddings? } */
export function createLoopbackProvider({ id, dialect, endpoint, model, contract = RUNTIME_CONTRACT, template_kwargs, now = () => performance.now() }) {
  const D = DIALECTS[dialect];
  if (!D) throw new InferenceError("invalid_request", "unknown dialect");
  const target = parseEndpoint(endpoint);
  const wireModel = D.wire_model ?? model.wire_id ?? model.id;
  const features = [...D.features, ...(model.embeddings ? ["embeddings"] : [])];

  async function generate(call, { signal } = {}) {
    const body = {
      model: wireModel, messages: call.messages, [D.max_tokens]: call.max_output_tokens, temperature: call.temperature ?? 0,
      stream: true, stream_options: { include_usage: true },
      ...(call.stop?.length ? { stop: call.stop } : {}),
      ...(call.seed !== undefined ? { seed: call.seed } : {}),
      ...(template_kwargs ? { chat_template_kwargs: template_kwargs } : {}),
      /* A warm prefix can change float rounding, so a seeded call starts cold. */
      ...(dialect === "llama.cpp" ? { cache_prompt: call.seed === undefined } : {}),
    };
    if (call.response_format === "json") {
      const schema = currentScope()?.schema;
      body.response_format = schema ? { type: "json_schema", json_schema: { name: "output", strict: true, schema } } : { type: "json_object" };
    }
    const t0 = now();
    return request(target, { method: "POST", path: "/v1/chat/completions", body, signal, onResponse: async (res) => {
      if (res.statusCode !== 200) throw httpFailure(res.statusCode, await readAll(res));
      let text = "", reasoning = 0, refusal = false, finish = null, usage = null, ttft = null, served = null, timings = null, done = false;
      const proposals = new Map();
      for await (const data of events(res, 64 * 1024 + call.max_output_tokens * 4096)) {
        if (data === "[DONE]") { done = true; break; }
        let j;
        try { j = JSON.parse(data); } catch { throw new InferenceError("malformed_output", "event is not JSON"); }
        if (j.error) throw httpFailure(j.error.code ?? 500, data);
        if (typeof j.model === "string") served ??= j.model;
        if (j.usage) usage = j.usage;
        if (j.timings) timings = j.timings;
        const c = j.choices?.[0];
        if (!c) continue;
        const d = c.delta ?? {};
        const think = d.reasoning_content ?? d.reasoning;
        if (ttft === null && (d.content || think || d.tool_calls)) ttft = now() - t0;
        if (typeof d.content === "string" && d.content) { text += d.content; emit(d.content); }
        if (typeof think === "string") reasoning += think.length;
        if (d.refusal) refusal = true;
        for (const t of d.tool_calls ?? []) {
          const p = proposals.get(t.index ?? 0) ?? { name: "", arguments: "" };
          p.name += t.function?.name ?? ""; p.arguments += t.function?.arguments ?? "";
          proposals.set(t.index ?? 0, p);
        }
        if (c.finish_reason) finish = c.finish_reason;
      }
      if (!done && finish === null) throw new InferenceError("backend_error", "stream ended early");
      const pt = usage?.prompt_tokens, ot = usage?.completion_tokens;
      note({
        ttft_ms: ttft, total_ms: now() - t0, reasoning_chars: reasoning, finish_reason: finish, served_model: D.reports_model ? served : null,
        ...(count(pt) ? { tokens_in: pt } : {}), ...(count(ot) ? { tokens_out: ot } : {}),
        ...(timings ? { prompt_ms: timings.prompt_ms ?? null, decode_ms: timings.predicted_ms ?? null } : {}),
        tool_proposals: [...proposals.values()].slice(0, 16).map((p) => Object.freeze({ name: p.name.slice(0, 128), arguments: p.arguments.slice(0, 16384), executable: false })),
      });
      if (D.reports_model && served !== null && served !== wireModel) throw new InferenceError("backend_identity_mismatch", "served model differs");
      if (refusal || finish === "content_filter") throw new InferenceError("refused_by_model");
      if (!count(pt) || !count(ot)) throw new InferenceError("usage_missing");
      if (finish === "length" && ot < call.max_output_tokens) throw new InferenceError("context_exceeded", "backend context full");
      return { text, finish_reason: finish === "length" ? "length" : "stop", usage: { prompt_tokens: pt, output_tokens: ot } };
    } });
  }

  async function embed({ texts, signal }) {
    if (!model.embeddings) throw new InferenceError("capability_unsupported", "embeddings");
    return request(target, { method: "POST", path: "/v1/embeddings", body: { model: wireModel, input: texts, encoding_format: "float" }, signal, onResponse: async (res) => {
      const raw = await readAll(res, 256 * 1024 * 1024);
      if (res.statusCode !== 200) throw httpFailure(res.statusCode, raw);
      let j; try { j = JSON.parse(raw); } catch { throw new InferenceError("malformed_output"); }
      const rows = [...(j.data ?? [])].sort((a, b) => a.index - b.index).map((r) => r.embedding);
      const dim = rows[0]?.length;
      if (rows.length !== texts.length || !dim || rows.some((r) => r.length !== dim || r.some((x) => !Number.isFinite(x)))) throw new InferenceError("malformed_output", "embedding shape");
      if (!count(j.usage?.prompt_tokens)) throw new InferenceError("usage_missing");
      return { vectors: rows.map((r) => Float64Array.from(r)), dim, tokens_in: j.usage.prompt_tokens };
    } });
  }

  return {
    id, locality: "loopback", endpoint, dialect,
    async capabilities({ signal } = {}) {
      await checkHealth(endpoint, { signal });
      return { contract, models: [{ id: model.id, context_tokens: model.context_tokens, max_output_tokens: model.max_output_tokens, features }] };
    },
    generate, embed,
  };
}
