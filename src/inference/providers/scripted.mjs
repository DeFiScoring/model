/* Deterministic in-process backend (#10). It runs no model: respond(call)
 * decides the text. A pass against it says nothing about local readiness. */
import { InferenceError } from "../errors.mjs";
import { RUNTIME_CONTRACT } from "../ports.mjs";
import { emit, note } from "../scope.mjs";
export const countTokens = (s) => Math.ceil(Buffer.byteLength(s) / 4);

export function createScriptedProvider({ id = "scripted", contract = RUNTIME_CONTRACT, model, respond = () => "ok", latency_ms = 0, features = ["chat", "json-output", "seed-determinism", "stop-sequences"] }) {
  const calls = [];
  return {
    id, locality: "in-process", calls, synthetic: true,
    async capabilities() { return { contract, models: [{ id: model.id, context_tokens: model.context_tokens, max_output_tokens: model.max_output_tokens, features }] }; },
    async generate(call, { signal } = {}) {
      calls.push(call);
      if (latency_ms) await new Promise((resolve, reject) => {
        const t = setTimeout(resolve, latency_ms);
        signal?.addEventListener("abort", () => { clearTimeout(t); reject(new InferenceError("cancelled")); }, { once: true });
      });
      const r = await respond(call);
      const text = typeof r === "string" ? r : r.text;
      const all = countTokens(text), out = Math.min(all, call.max_output_tokens);
      const usage = { prompt_tokens: call.messages.reduce((n, m) => n + countTokens(m.content), 0), output_tokens: out };
      const finish_reason = all > out ? "length" : "stop";
      if (text) emit(all > out ? Buffer.from(text).subarray(0, out * 4).toString("utf8") : text);
      note({ synthetic: true, tool_proposals: [], finish_reason, tokens_in: usage.prompt_tokens, tokens_out: out });
      return {
        text: all > out ? Buffer.from(text).subarray(0, out * 4).toString("utf8") : text,
        finish_reason, usage,
      };
    },
  };
}
