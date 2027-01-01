/** Invoked by the Python installed integration test with real synthetic workflow bundles. */
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { performance } from "node:perf_hooks";
import {
  Client,
  isScopedSpecialistRequest,
  isSpecialistRequest,
  type JsonObject,
  readScopedSpecialist,
  readSpecialist,
} from "../src/index.ts";
import { parse } from "../src/json.ts";
import { ProcessTransport } from "../src/process.ts";
import type { SpecialistResult } from "../src/specialist.ts";
import { read, refused } from "./support.ts";

const [program, home, tools, pin, revision, supported, abstained, operator, account, release, notice] = process.argv.slice(2);
assert.ok(program && home && tools && pin && revision && supported && abstained);
const golden = read("native/python/tests/platform_contract/specialist-golden.v1.json");
assert.ok(golden && typeof golden === "object" && !Array.isArray(golden));
const defaults = (golden as JsonObject)["request"];
const cases = (golden as JsonObject)["cases"];
assert.ok(defaults && typeof defaults === "object" && !Array.isArray(defaults) && Array.isArray(cases));
const scratch = mkdtempSync(join(tmpdir(), "dsi-specialist-"));
const pids = join(scratch, "pids");
process.on("exit", () => rmSync(scratch, { recursive: true, force: true }));
const client = new Client({
  transport: new ProcessTransport({
    program: "/bin/sh",
    args: [
      "-c",
      'printf "%s\n" "$$" >>"$1"; shift; exec "$@"',
      "specialist-probe",
      pids,
      program,
      "platform",
      "serve",
      "--synthetic-cohort-digest",
      pin,
      "--specialist-tools",
      tools,
    ],
    env: { DSI_HOME: home, PATH: "/usr/bin:/bin" },
  }),
});
const options = { deadlineMs: 35_000 };
const request = (report: string) => {
  const r = parse(JSON.stringify({ ...(defaults as JsonObject), revision, report }));
  assert.ok(isSpecialistRequest(r));
  return r;
};
const timings: number[] = [];
let size = 0;
const repetitions = Number(process.env["DSI_SPECIALIST_MEASURE"] ?? 2);
for (let i = 0; i < repetitions; i++) {
  const choice = i % 2;
  const start = performance.now();
  let actual: SpecialistResult;
  try {
    actual = await readSpecialist(client, request(choice ? abstained : supported), options);
  } catch (error) {
    throw new Error(`specialist call ${i + 1} of ${repetitions} failed`, { cause: error });
  }
  timings.push(performance.now() - start);
  const { status, reason, value } = actual;
  const field = value && { field: value.field, decimal: value.decimal, unit: value.unit };
  assert.deepEqual({ status, reason, value: field }, cases[choice]);
  size = Math.max(size, Buffer.byteLength(JSON.stringify(actual)));
}
await refused("revision_changed", () => readSpecialist(client, request(supported), { ...options, revision: "f".repeat(40) }));
await refused("cancelled", () => readSpecialist(client, request(supported), { ...options, signal: AbortSignal.abort() }));
if (operator) {
  const scoped = new Client({
    transport: new ProcessTransport({
      program,
      args: ["platform", "serve", "--synthetic-cohort-digest", pin, "--specialist-tools", tools, "--specialist-operator", operator],
      env: { DSI_HOME: home, PATH: "/usr/bin:/bin" },
    }),
  });
  const bound = parse(
    JSON.stringify({
      schema: "dsi.platform-specialist-scoped-request.v1",
      account,
      release,
      notice,
      projection: request(supported),
    }),
  );
  assert.ok(isScopedSpecialistRequest(bound));
  assert.equal((await readScopedSpecialist(scoped, bound, options)).projection.value?.decimal, "90");
  await refused("not_available", () => readScopedSpecialist(scoped, { ...bound, account: "unbound-offline-account" }, options));
  await refused("not_available", () => readSpecialist(scoped, request(supported), options));
  await refused("cancelled", () => readScopedSpecialist(scoped, bound, { ...options, signal: AbortSignal.abort() }));
}

const cold = timings[0];
timings.sort((a, b) => a - b);
const children = readFileSync(pids, "utf8").trim().split("\n").map(Number);
assert.equal(children.length, repetitions);
for (const pid of children) assert.throws(() => process.kill(pid, 0), { code: "ESRCH" });
process.stdout.write(
  JSON.stringify({
    calls: repetitions,
    cold,
    p50: timings[Math.ceil(repetitions * 0.5) - 1],
    p95: timings[Math.ceil(repetitions * 0.95) - 1],
    size,
  }),
);
