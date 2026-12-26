import assert from "node:assert/strict";
import { test } from "node:test";
import {
  Client,
  canonical,
  canonicalDigest,
  contractProblems,
  digest,
  isRequest,
  isResponse,
  type Json,
  type JsonObject,
  MockTransport,
  type Reply,
  type Request,
} from "../src/index.ts";
import { any, read, refused } from "./support.ts";

const client = (reply: (r: Request) => Reply | Promise<Reply>, maxInFlight = 8) => {
  const transport = new MockTransport(reply);
  return { transport, client: new Client({ transport, maxInFlight }) };
};
const now = { deadlineMs: 1000 };

test("the shared messages are accepted and refused as in the other languages", async () => {
  const cases = (read("migration/contracts/vectors/messages.v1.json") as JsonObject)["cases"] as readonly JsonObject[];
  assert.ok(cases.length > 15);
  for (const { message, name, value, problems } of cases) {
    const check = message === "process-request" ? isRequest : isResponse;
    assert.equal(await check(value ?? null), (problems as Json[]).length === 0, String(name));
  }
});

test("an answer is checked and typed", async () => {
  const { client: c, transport } = client(() => ({ output: ["rule:approval_not_by_human"] }));
  assert.deepEqual(await c.call(contractProblems, { contract: "decision", value: {} }, now), ["rule:approval_not_by_human"]);
  const sent = transport.requests[0];
  assert.equal(sent?.input_digest, await digest({ contract: "decision", value: {} }));
  assert.deepEqual([sent?.deadline_ms, sent?.revision], [1000, null]);
});

test("an answer that does not fit the request is never read", async () => {
  const error = (m: JsonObject, e: Json): JsonObject => ({ ...m, output: null, output_digest: null, error: e });
  const cases: [string, (m: JsonObject) => Json | string][] = [
    ["invalid_process_response", (m) => ({ ...m, schema: "dsi.process-response.v2" })],
    ["invalid_process_response", (m) => ({ ...m, note: "SECRET" })],
    ["invalid_process_response", ({ error: _, ...m }) => m],
    ["invalid_process_response", (m) => ({ ...m, output: { a: 2 } })],
    ["invalid_process_response", (m) => ({ ...m, output_digest: null })],
    ["invalid_process_response", (m) => ({ ...m, error: { kind: "failed", code: "x" } })],
    ["invalid_process_response", (m) => error(m, { kind: "ok", code: "fine" })],
    ["invalid_process_response", (m) => error(m, { kind: "failed", code: "SECRET text" })],
    ["invalid_process_response", (m) => error(m, { kind: "failed", code: "x", more: 1 })],
    ["invalid_process_response", () => []],
    ["answer_for_another_request", (m) => ({ ...m, id: "request.999" })],
    ["answer_for_another_request", (m) => ({ ...m, input_digest: "0".repeat(64) })],
    ["malformed_json", () => "SECRET not json\n"],
    ["duplicate_name", (m) => `${canonical(m).replace('"id"', '"id":"x","id"')}\n`],
    ["message_truncated", (m) => canonical(m)],
    ["answer_repeated", (m) => `${canonical(m)}\n${canonical(m)}\n`],
    ["peer_gave_no_answer", () => ""],
  ];
  for (const [code, change] of cases) {
    const { client: c } = client(async ({ id, input_digest }) => {
      const output = { a: 1 };
      const m = change({ schema: "dsi.process-response.v1", id, input_digest, output, output_digest: await digest(output), error: null });
      return { text: typeof m === "string" ? m : `${canonical(m)}\n` };
    });
    assert.equal((await refused(code, () => c.call(any("echo"), { x: 1 }, now))).origin, "adapter");
  }
});

test("a refusal of the native side stays a refusal", async () => {
  const { client: c } = client(() => ({ error: { kind: "refused", code: "approval_expired" } }));
  const error = await refused("approval_expired", () => c.call(any("echo"), {}, now));
  assert.deepEqual([error.kind, error.origin], ["refused", "native"]);
});

test("input and output need their form", async () => {
  const { client: c, transport } = client(() => ({ output: { digest: "SECRET" } }));
  await refused("output_form_invalid", () => c.call(canonicalDigest, { text: "1" }, now));
  await refused("input_form_invalid", () => c.call(canonicalDigest, { text: "1", more: 2 } as { text: string }, now));
  await refused("unsafe_integer", () => c.call(any("echo"), { wei: 2 ** 60 }, now));
  await refused("lone_surrogate", () => c.call(any("echo"), "\ud800", now));
  await refused("invalid_process_request", () => c.call(any("echo"), {}, { ...now, revision: "main" }));
  await refused("invalid_process_request", () => c.call(any("rm -rf"), {}, now));
  for (const deadlineMs of [0, -1, 1.5, 10 ** 9, Number.NaN]) {
    await refused("invalid_process_request", () => c.call(any("echo"), {}, { deadlineMs }));
  }
  assert.equal(transport.requests.length, 1);
});

test("a deadline and a cancellation end the call", async () => {
  const { client: c, transport } = client(() => "never");
  assert.equal((await refused("deadline_exceeded", () => c.call(any("echo"), {}, { deadlineMs: 20 }))).kind, "unavailable");
  const stop = new AbortController();
  setTimeout(() => stop.abort(), 20);
  assert.equal((await refused("cancelled", () => c.call(any("echo"), {}, { deadlineMs: 5000, signal: stop.signal }))).kind, "abstained");
  await refused("cancelled", () => c.call(any("echo"), {}, { deadlineMs: 5000, signal: AbortSignal.abort() }));
  assert.equal(transport.requests.length, 2, "a call that was cancelled before its start is never sent");
});

test("a transport that ignores the signal cannot hold the caller", async () => {
  const { client: c } = client(() => new Promise(() => {}));
  await refused("deadline_exceeded", () => c.call(any("echo"), {}, { deadlineMs: 20 }));
});

test("there is no queue: too many calls are refused", async () => {
  const { client: c } = client(() => "never", 2);
  const open = [1, 2].map(() => refused("deadline_exceeded", () => c.call(any("echo"), {}, { deadlineMs: 50 })));
  await refused("too_many_calls", () => c.call(any("echo"), {}, now));
  await Promise.all(open);
  await refused("deadline_exceeded", () => c.call(any("echo"), {}, { deadlineMs: 20 }));
});

test("an unknown failure of a transport does not leak its text", async () => {
  const { client: c } = client(() => {
    throw new Error("SECRET path");
  });
  await refused("transport_failed", () => c.call(any("echo"), {}, now));
});
