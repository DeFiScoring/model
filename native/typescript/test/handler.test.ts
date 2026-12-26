import assert from "node:assert/strict";
import { test } from "node:test";
import { Client, canonicalDigest, digest, handler, MockTransport, sha256 } from "../src/index.ts";
import { ProcessTransport } from "../src/process.ts";
import { refused } from "./support.ts";

const mock = new MockTransport(async (r) => {
  const { text } = r.input as { text: string };
  return { output: { canonical: text, digest: await sha256(text) } };
});
const client = new Client({ transport: mock });
const seen: string[] = [];
const options = {
  client,
  commands: [canonicalDigest],
  deadlineMs: 1000,
  maxBodyBytes: 1000,
  authenticate: async (proof: string, command: string) => {
    seen.push(command);
    return proof === "good";
  },
};
const ask = (path = "/v1/canonical.digest", init: RequestInit = {}) =>
  new Request(`https://dsi.invalid${path}`, {
    method: "POST",
    headers: { authorization: "Bearer good", "content-type": "application/json" },
    body: '{"text":"1"}',
    ...init,
  });

test("an answer says that it is a mock", async () => {
  const r = await handler(options).fetch(ask());
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("x-dsi-mode"), "mock");
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.deepEqual(await r.json(), { mode: "mock", output: { canonical: "1", digest: await digest(1) } });
});

test("everything else is refused before the client is asked", async () => {
  const h = handler(options);
  const before = mock.requests.length;
  const json = { authorization: "Bearer good", "content-type": "application/json" };
  const { authenticate: _, ...open } = options;
  for (const [status, code, answer] of [
    [404, "unknown_command", h.fetch(ask("/v1/score.wallet"))],
    [404, "unknown_command", h.fetch(ask("/v2/canonical.digest"))],
    [405, "method_not_allowed", h.fetch(new Request("https://dsi.invalid/v1/canonical.digest"))],
    [401, "not_authenticated", h.fetch(ask(undefined, { headers: { "content-type": "application/json" } }))],
    [401, "not_authenticated", h.fetch(ask(undefined, { headers: { ...json, authorization: "Basic good" } }))],
    [401, "not_authenticated", handler(open).fetch(ask())],
    [403, "not_allowed", h.fetch(ask(undefined, { headers: { ...json, authorization: "Bearer SECRET" } }))],
    [415, "content_type_not_json", h.fetch(ask(undefined, { headers: { ...json, "content-type": "text/plain" } }))],
    [400, "message_too_large", h.fetch(ask(undefined, { body: `{"text":"${"x".repeat(2000)}"}` }))],
    [400, "duplicate_name", h.fetch(ask(undefined, { body: '{"text":1,"text":2}' }))],
    [400, "invalid_utf8", h.fetch(ask(undefined, { body: new Uint8Array([0x22, 0xff, 0x22]) }))],
    [400, "input_form_invalid", h.fetch(ask(undefined, { body: '{"text":"1","role":"human-owner"}' }))],
  ] as const) {
    const r = await answer;
    const text = await r.text();
    assert.equal(r.status, status, `${code}: ${text}`);
    assert.deepEqual(JSON.parse(text), { error: code });
  }
  assert.equal(mock.requests.length, before);
  assert.ok(seen.every((o) => o === "canonical.digest"));
});

test("a failing check of the proof refuses and leaks nothing", async () => {
  const h = handler({
    ...options,
    authenticate: () => {
      throw new Error("SECRET");
    },
  });
  const r = await h.fetch(ask());
  assert.equal(r.status, 500);
  assert.deepEqual(await r.json(), { error: "internal" });
  const truthy = handler({ ...options, authenticate: async () => "yes" as unknown as boolean });
  assert.equal((await truthy.fetch(ask())).status, 403);
});

test("a real transport is refused", async () => {
  const real = new Client({ transport: new ProcessTransport({ program: "/bin/cat" }) });
  await refused("handler_is_mock_only", () => handler({ ...options, client: real }));
});
