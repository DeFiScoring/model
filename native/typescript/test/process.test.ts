import assert from "node:assert/strict";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Client, canonical, canonicalDigest, contractProblems, digest, type Json, type JsonObject } from "../src/index.ts";
import { ProcessTransport } from "../src/process.ts";
import { any, ENV, read, refused, service } from "./support.ts";

const now = { deadlineMs: 10_000 };
const good = async () => {
  const output = 2;
  const head = { schema: "dsi.process-response.v1", id: "request.1", input_digest: await digest(1) };
  return Buffer.from(`${canonical({ ...head, output, output_digest: await digest(output), error: null })}\n`).toString("base64");
};
/** A program that behaves as the script says. `say` writes one good answer. */
const shell = async (script: string) => {
  const args = ["-c", `say() { echo ${await good()} | base64 -d; }; cat >/dev/null; ${script}`];
  return new Client({ transport: new ProcessTransport({ program: "/bin/sh", args, env: ENV }) });
};

test("TypeScript and Python agree on text, digests and contracts over a real process", async () => {
  const c = new Client({ transport: service() });
  const documents = (read("migration/contracts/vectors/documents.v1.json") as JsonObject)["accepted"] as readonly JsonObject[];
  const texts = documents.filter((d) => d["strict"] === null).map((d) => d["text"] as string);
  assert.deepEqual(await c.call(any("echo"), texts, { ...now, revision: "a".repeat(40) }), texts);
  for (const d of documents.slice(0, 6)) {
    const got = await c.call(canonicalDigest, { text: d["text"] as string }, now);
    assert.deepEqual(got, { canonical: d["canonical"], digest: d["digest"] });
  }
  const samples = (read("migration/contracts/vectors/contracts.v1.json") as JsonObject)["samples"] as JsonObject;
  assert.deepEqual(await c.call(contractProblems, { contract: "receipt", value: samples["receipt"] ?? null }, now), []);
  const error = await refused("not_allowed", () => c.call(any("refuse"), null, now));
  assert.deepEqual([error.kind, error.origin], ["refused", "native"]);
  await refused("unknown_command", () => c.call(any("score.wallet"), {}, now));
});

test("a program that misbehaves is never believed", async () => {
  for (const [script, code] of [
    ["exit 0", "peer_gave_no_answer"],
    ["echo SECRET >&2; exit 1", "peer_gave_no_answer"],
    ["say; exit 3", "peer_failed"],
    ["say; say", "answer_repeated"],
    ["say; printf x", "answer_repeated"],
    ["echo hello", "malformed_json"],
    ["say | head -c 40", "message_truncated"],
    ["say | sed s/v1/v2/", "invalid_process_response"],
    [`say | sed 's/"output":2/"output":3/'`, "invalid_process_response"],
    ["say | sed s/request.1/request.2/", "answer_for_another_request"],
    ["yes ' ' | tr -d '\\n'", "message_too_large"],
  ] as const) {
    const c = await shell(script);
    await refused(code, () => c.call(any("echo"), 1, now));
  }
  assert.equal(await (await shell("say")).call(any("echo"), 1, now), 2);
});

test("a deadline and a cancellation end the whole process group", async (t) => {
  const folder = mkdtempSync(join(tmpdir(), "dsi-ts-"));
  t.after(() => rmSync(folder, { recursive: true }));
  const mark = join(folder, "late");
  const c = await shell(`(sleep 1; touch ${mark}) & sleep 30`);
  await refused("deadline_exceeded", () => c.call(any("echo"), 1, { deadlineMs: 200 }));
  await refused("cancelled", () => c.call(any("echo"), 1, { deadlineMs: 5000, signal: AbortSignal.timeout(200) }));
  const holds = await shell("say; (sleep 30) & exit 0");
  await refused("deadline_exceeded", () => holds.call(any("echo"), 1, { deadlineMs: 200 }));
  await new Promise((r) => setTimeout(r, 1200));
  assert.equal(existsSync(mark), false);
});

test("what is wrong before the start", async () => {
  await refused("program_path_not_absolute", () => new ProcessTransport({ program: "python3" }));
  const c = new Client({ transport: new ProcessTransport({ program: "/not/there" }) });
  await refused("peer_not_started", () => c.call(any("echo"), {}, now));
  await refused("message_too_large", () => c.call(any("echo"), "x".repeat(8 * 1024 * 1024), now));
});

test("the own environment is not passed on, and an argument is never read by a shell", async (t) => {
  process.env["DSI_TEST_SECRET"] = "SECRET";
  t.after(() => delete process.env["DSI_TEST_SECRET"]);
  const clean = await shell('test -z "$DSI_TEST_SECRET" && say');
  assert.equal(await clean.call(any("echo"), 1, now), 2);
  const tricky: Json = "$(touch x); y";
  const args = ["-c", `test "$1" = '${tricky}' && cat >/dev/null && echo ${await good()} | base64 -d`, "sh", tricky as string];
  const c = new Client({ transport: new ProcessTransport({ program: "/bin/sh", args, env: ENV }) });
  assert.equal(await c.call(any("echo"), 1, now), 2);
});
