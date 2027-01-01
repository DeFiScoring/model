import assert from "node:assert/strict";
import { test } from "node:test";
import {
  Client,
  digest,
  isScopedSpecialistRequest,
  isSpecialistRequest,
  type JsonObject,
  MockTransport,
  parse,
  readScopedSpecialist,
  readSpecialist,
  type SpecialistRequest,
} from "../src/index.ts";
import { read, refused } from "./support.ts";

const vectors = read("native/python/tests/platform_contract/specialist-golden.v1.json") as JsonObject;
const sample = { ...(vectors["request"] as JsonObject), report: "a".repeat(64), revision: "a".repeat(40) };
assert.ok(isSpecialistRequest(sample));
const r: SpecialistRequest = sample;
const golden = (vectors["cases"] as readonly JsonObject[])[0] as JsonObject;

const field = { ...(golden["value"] as JsonObject), output_digest: "b".repeat(64) };

async function output(now: number): Promise<JsonObject> {
  return {
    ...golden,
    schema: "dsi.platform-specialist-result.v1",
    request: await digest(r),
    report: r.report,
    revision: r.revision,
    audience: "public",
    chain_id: r.chain_id,
    as_of_ms: now - 2,
    issued_at_ms: now - 1,
    expires_at_ms: now + 60_000,
    profile: { id: "liquidity-liquidation", version: "1.1.0", digest: "a".repeat(64) },
    family: "depth-under-stress",
    data: "synthetic",
    use: "development_only",
    basis: "scenario",
    method: "liquidity.constant_product",
    method_version: "1",
    engine_digest: "a".repeat(64),
    receipt_digest: "a".repeat(64),
    source: { kind: "synthetic_cohort", digest: "c".repeat(64) },
    value: field,
  };
}

test("the typed specialist reader keeps exact decimals and denies mismatched or unsupported responses", async () => {
  const now = Date.now();
  const out = await output(now);
  const ask = (output: JsonObject) =>
    readSpecialist(new Client({ transport: new MockTransport(() => ({ output })) }), r, { deadlineMs: 2000 });
  assert.equal((await ask({ ...out, value: { ...field, decimal: "900719925474099312345" } })).value?.decimal, "900719925474099312345");
  for (const change of [
    { schema: "dsi.platform-specialist-result.v2" },
    { data: "observed" },
    { score: 1 },
    { value: { ...field, unit: "whole_tokens" } },
    { value: { ...field, decimal: 90 } },
    { value: { ...field, decimal: "90\n" } },
    { source: { kind: "synthetic_cohort", digest: "c".repeat(64), locator: "private" } },
  ])
    await refused("output_form_invalid", () => ask({ ...out, ...change }));
  await refused("result_for_another_request", () => ask({ ...out, request: "b".repeat(64) }));
  await refused("stale_report", () => ask({ ...out, expires_at_ms: now }));
});

test("the scoped reader denies cross-account, stale, and incompatible snapshots", async () => {
  const fixture = read("native/python/tests/platform_contract/specialist-scoped-golden.v1.json") as JsonObject;
  const now = Date.now();
  const projection = await output(now);
  const request = parse(
    JSON.stringify({
      schema: fixture["request_schema"],
      account: fixture["account"],
      release: fixture["release"],
      notice: fixture["notice"],
      projection: r,
    }),
  );
  assert.ok(isScopedSpecialistRequest(request));
  const resultSchema = fixture["result_schema"];
  const anotherAccount = fixture["another_account"];
  assert.ok(typeof resultSchema === "string" && typeof anotherAccount === "string");
  const result = {
    schema: resultSchema,
    request: await digest(request),
    account: request.account,
    release: request.release,
    notice: request.notice,
    approval_digest: "a".repeat(64),
    expires_at_ms: now + 10_000,
    projection,
  };
  const ask = (output: JsonObject) =>
    readScopedSpecialist(new Client({ transport: new MockTransport(() => ({ output })) }), request, { deadlineMs: 2000 });

  assert.equal((await ask(result)).projection.value?.decimal, "90");
  for (const change of [{ account: anotherAccount }, { release: `2:${"a".repeat(64)}` }, { notice: "c".repeat(64) }]) {
    await refused("result_for_another_request", () => ask({ ...result, ...change }));
  }
  await refused("stale_report", () => ask({ ...result, expires_at_ms: now }));
  await refused("output_form_invalid", () => ask({ ...result, expires_at_ms: now + 80_000 }));
  await refused("output_form_invalid", () => ask({ ...result, schema: "dsi.platform-specialist-scoped-result.v2" }));
  await refused("output_form_invalid", () =>
    ask({ ...result, projection: { ...projection, schema: "dsi.platform-specialist-result.v2" } }),
  );
  await refused("output_form_invalid", () =>
    ask({ ...result, projection: { ...projection, status: "abstained", reason: "calculation_incomplete" } }),
  );
  const partial = { ...projection, status: "abstained", reason: "calculation_incomplete", value: null };
  assert.equal((await ask({ ...result, projection: partial })).projection.value, null);
});
