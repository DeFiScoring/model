import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ANSWER,
  Client,
  canonical,
  canonicalDigest,
  contractProblems,
  digest,
  type Json,
  type JsonObject,
  MockTransport,
  type Reply,
} from "../src/index.ts";
import { any, read, refused } from "./support.ts";

const client = (
  reply: (r: Parameters<ConstructorParameters<typeof MockTransport>[0]>[0]) => Reply | Promise<Reply>,
  extra: { maxInFlight?: number; nextId?: () => string } = {},
) => {
  const transport = new MockTransport(reply);
  return { transport, client: new Client({ transport, ...extra }) };
};
const now = { deadlineMs: 1000 };

test("an answer is checked and typed", async () => {
  const { client: c, transport } = client(() => ({ output: { problems: ["rule:approval_not_by_human"] } }));
  const { problems } = await c.call(contractProblems, { contract: "decision", value: {} }, now);
  assert.deepEqual(problems, ["rule:approval_not_by_human"]);
  const sent = transport.requests[0];
  assert.equal(sent?.input_digest, await digest({ contract: "decision", value: {} }));
  assert.equal(sent?.timeout_ms, 1000);
  assert.equal(sent?.revision, "");
});

test("an answer that does not fit the request is never read", async () => {
  const cases: [string, (m: JsonObject) => Json | string][] = [
    ["protocol_version_unknown", (m) => ({ ...m, schema: "dsi.process-answer.v1" })],
    ["response_fields_unknown", (m) => ({ ...m, note: "SECRET" })],
    ["response_fields_unknown", ({ input_digest: _, ...m }) => m],
    ["response_fields_unknown", ({ result: _, ...m }) => m],
    ["response_fields_unknown", (m) => ({ ...m, error: { kind: "failed", code: "x" } })],
    ["response_to_another_request", (m) => ({ ...m, id: "request.999" })],
    ["input_digest_mismatch", (m) => ({ ...m, input_digest: "0".repeat(64) })],
    ["response_malformed", () => "SECRET not json"],
    ["response_malformed", () => []],
    ["response_malformed", (m) => canonical(m).replace('"id"', '"id":"x","id"')],
    ["response_error_malformed", ({ result: _, ...m }) => ({ ...m, error: { kind: "ok", code: "fine" } })],
    ["response_error_malformed", ({ result: _, ...m }) => ({ ...m, error: { kind: "failed", code: "SECRET text" } })],
    ["response_error_malformed", ({ result: _, ...m }) => ({ ...m, error: { kind: "failed", code: "x", more: 1 } })],
    ["response_error_malformed", ({ result: _, ...m }) => ({ ...m, error: null })],
  ];
  for (const [code, change] of cases) {
    const { client: c } = client((r) => {
      const m = change({ schema: ANSWER, id: r.id, input_digest: r.input_digest, result: { a: 1 } });
      return { line: typeof m === "string" ? m : canonical(m) };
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
  await refused("output_form_invalid", () => c.call(canonicalDigest, { value: 1 }, now));
  await refused("input_form_invalid", () => c.call(canonicalDigest, { value: 1, more: 2 } as { value: Json }, now));
  await refused("unsafe_integer", () => c.call(canonicalDigest, { value: { wei: 2 ** 60 } }, now));
  await refused("revision_invalid", () => c.call(any("echo"), {}, { ...now, revision: "main" }));
  await refused("method_name_invalid", () => c.call(any("rm -rf"), {}, now));
  for (const deadlineMs of [0, -1, 1.5, Number.NaN, 10 ** 9])
    await refused("deadline_invalid", () => c.call(any("echo"), {}, { deadlineMs }));
  assert.equal(transport.requests.length, 1);
});

test("a deadline and a cancellation end the call and tell the other side", async () => {
  const { client: c, transport } = client(() => "never");
  assert.equal((await refused("deadline_exceeded", () => c.call(any("echo"), {}, { deadlineMs: 20 }))).kind, "unavailable");
  const stop = new AbortController();
  setTimeout(() => stop.abort(), 20);
  assert.equal((await refused("cancelled", () => c.call(any("echo"), {}, { deadlineMs: 5000, signal: stop.signal }))).kind, "abstained");
  assert.deepEqual(transport.cancelled, ["request.1", "request.2"]);
  await refused("cancelled", () => c.call(any("echo"), {}, { deadlineMs: 5000, signal: AbortSignal.abort() }));
  assert.equal(transport.requests.length, 2, "a call that was cancelled before its start is never sent");
});

test("a transport that ignores the signal cannot hold the caller", async () => {
  const { client: c } = client(() => new Promise(() => {}));
  await refused("deadline_exceeded", () => c.call(any("echo"), {}, { deadlineMs: 20 }));
});

test("there is no queue: too many requests are refused", async () => {
  const { client: c } = client(() => "never", { maxInFlight: 2 });
  const open = [1, 2].map(() => refused("deadline_exceeded", () => c.call(any("echo"), {}, { deadlineMs: 50 })));
  await refused("too_many_requests_in_flight", () => c.call(any("echo"), {}, now));
  await Promise.all(open);
  const same = client(() => "never", { nextId: () => "request.same" }).client;
  const first = refused("deadline_exceeded", () => same.call(any("echo"), {}, { deadlineMs: 50 }));
  await refused("request_id_in_use", () => same.call(any("echo"), {}, now));
  await first;
});

test("an unknown failure of a transport does not leak its text", async () => {
  const { client: c } = client(() => {
    throw new Error("SECRET path");
  });
  await refused("transport_failed", () => c.call(any("echo"), {}, now));
});

test("the vectors of the evaluator hold through the client", async () => {
  const cases = (read("native/python/eval/tests/vectors/canonical.v1.json") as JsonObject)["cases"] as readonly JsonObject[];
  const { client: c } = client((r) => ({ output: { echo: r.input } }));
  assert.deepEqual(await c.call(any("echo"), { cases }, now), { echo: { cases } });
});
