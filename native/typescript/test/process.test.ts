import assert from "node:assert/strict";
import { test } from "node:test";
import { Client, canonicalDigest, contractProblems, digest, type Json, type JsonObject } from "../src/index.ts";
import { ProcessTransport } from "../src/process.ts";
import { any, peer, read, refused } from "./support.ts";

const now = { deadlineMs: 10_000 };

test("TypeScript and Python agree on bytes, digests and contracts over a real process", async (t) => {
  const c = new Client({ transport: peer("serve"), maxInFlight: 64 });
  t.after(() => c.close());
  const cases = (read("native/python/eval/tests/vectors/canonical.v1.json") as JsonObject)["cases"] as readonly JsonObject[];
  const values: Json[] = [
    ...cases.map((x) => x["canonical"] as string),
    "😀\ue000",
    { wei: (2n ** 256n - 1n).toString() },
    [0.1 + 0.2, 1e-7, -0],
  ];
  const got = await Promise.all(values.map((value) => c.call(canonicalDigest, { value }, now)));
  for (const [i, value] of values.entries()) assert.equal(got[i]?.digest, await digest(value));
  const samples = read("native/python/eval/tests/vectors/contract-samples.v1.json") as JsonObject;
  assert.deepEqual(await c.call(contractProblems, { contract: "receipt", value: samples["receipt"] ?? null }, now), { problems: [] });
  const decision = samples["decision"] as JsonObject;
  const byModel = { ...decision, decided_by: { ...(decision["decided_by"] as JsonObject), kind: "model" } };
  assert.deepEqual(await c.call(contractProblems, { contract: "decision", value: byModel }, now), {
    problems: ["rule:approval_not_by_human"],
  });
  assert.equal((await refused("method_unknown", () => c.call(any("score.wallet"), {}, now))).origin, "native");
});

test("a process that misbehaves is not believed", async (t) => {
  for (const [mode, code] of [
    ["exits", "process_ended"],
    ["version", "protocol_version_unknown"],
    ["extra_field", "response_fields_unknown"],
    ["other_id", "unexpected_output"],
    ["other_input", "input_digest_mismatch"],
    ["bad_error", "response_error_malformed"],
    ["text", "unexpected_output"],
    ["endless", "response_too_large"],
  ] as const) {
    const c = new Client({ transport: peer(mode, { maxLineChars: 200_000 }) });
    t.after(() => c.close());
    await refused(code, () => c.call(any("echo"), { a: 1 }, now));
  }
});

test("a cancelled request does not disturb the others, and a stuck process ends", async (t) => {
  const polite = new Client({ transport: peer("slow_but_polite", { graceMs: 5000 }) });
  t.after(() => polite.close());
  await refused("deadline_exceeded", () => polite.call(any("slow"), {}, { deadlineMs: 300 }));
  assert.deepEqual(await polite.call(any("echo"), { n: 2 }, now), { echo: { n: 2 } });

  const stuck = new Client({ transport: peer("silent", { graceMs: 50 }) });
  t.after(() => stuck.close());
  await refused("deadline_exceeded", () => stuck.call(any("slow"), {}, { deadlineMs: 300 }));
  await new Promise((r) => setTimeout(r, 200));
  await refused("process_did_not_stop", () => stuck.call(any("echo"), {}, now));
});

test("what is wrong before the start", async () => {
  await refused("program_path_not_absolute", () => new ProcessTransport({ program: "python3" }));
  const c = new Client({ transport: new ProcessTransport({ program: "/nonexistent/program" }) });
  await refused("process_did_not_start", () => c.call(any("echo"), {}, now));
  await c.close();
  const small = new Client({ transport: new ProcessTransport({ program: "/bin/cat", maxRequestChars: 100 }) });
  await refused("request_too_large", () => small.call(any("echo"), { text: "x".repeat(200) }, now));
  await small.close();
  await refused("transport_closed", () => small.call(any("echo"), {}, now));
});

test("the own environment is not passed on, and an argument is never read by a shell", async (t) => {
  process.env["DSI_TEST_SECRET"] = "SECRET";
  t.after(() => delete process.env["DSI_TEST_SECRET"]);
  const c = new Client({ transport: new ProcessTransport({ program: "/usr/bin/env", args: [] }) });
  t.after(() => c.close());
  // env prints nothing because the environment is empty, so the process just ends. A variable would be unexpected output.
  await refused("process_ended", () => c.call(any("echo"), {}, now));
  const echo = new Client({
    transport: new ProcessTransport({
      program: "/bin/sh",
      args: ["-c", 'test "$1" = "\\$(touch x); y" && exit 0; echo changed', "sh", "$(touch x); y"],
    }),
  });
  t.after(() => echo.close());
  await refused("process_ended", () => echo.call(any("echo"), {}, now));
});
