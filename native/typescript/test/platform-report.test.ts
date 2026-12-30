import assert from "node:assert/strict";
import { test } from "node:test";
import { Client, digest, type Json, type JsonObject, MockTransport, type PlatformReportRequest, platformReports } from "../src/index.ts";
import { read, refused } from "./support.ts";

const contract = read("native/python/dsi_intelligence/platform_contract/contract.v1.json");
const fixture = read("native/python/tests/platform_contract/consumer-vectors.v1.json") as {
  request: PlatformReportRequest;
  result: JsonObject;
  cases: readonly { name: string; code: string | null; now: number; result: JsonObject; request: JsonObject }[];
};

function change<T>(original: T, patches: JsonObject): T {
  const patched = structuredClone(original);
  for (const [path, value] of Object.entries(patches)) {
    const parts = path.split(".");
    const key = parts.pop() ?? "";
    let parent = patched as Record<string, Json>;
    for (const part of parts) parent = parent[part] as Record<string, Json>;
    if (value && typeof value === "object" && Object.hasOwn(value, "drop")) delete parent[key];
    else parent[key] = value;
  }
  return patched;
}

test("the typed report reader agrees with the Python consumer on the shared fixtures", async () => {
  const reader = await platformReports(contract);
  for (const row of fixture.cases) {
    const call = () => reader.accept(change(fixture.result, row.result), change(fixture.request, row.request), row.now);
    if (row.code === null) assert.equal((await call()).data, "synthetic", row.name);
    else await refused(row.code, call);
  }
  await refused("report_contract_changed", () => platformReports({ ...(contract as JsonObject), title: "Unknown version" }));
});

test("the report command uses the existing local protocol and binds the expected revision", async () => {
  const reader = await platformReports(contract);
  const now = new Date();
  const client = new Client({
    transport: new MockTransport(async (message) => {
      assert.equal(message.command, "platform.report");
      assert.equal(message.revision, fixture.request.revision);
      return {
        output: {
          ...fixture.result,
          request: await digest(message.input),
          as_of: now.toISOString(),
          issued_at: now.toISOString(),
          expires_at: new Date(now.getTime() + 60_000).toISOString(),
        },
      };
    }),
  });
  assert.equal((await reader.read(client, fixture.request, { deadlineMs: 2000 })).report, fixture.request.report);
  await refused("revision_changed", () => reader.read(client, fixture.request, { deadlineMs: 2000, revision: "0".repeat(40) }));
});
