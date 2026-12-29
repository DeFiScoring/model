import assert from "node:assert/strict";
import { test } from "node:test";
import { Client, digest, isSpecialistRequest, type JsonObject, MockTransport, readSpecialist } from "../src/index.ts";
import { read, refused } from "./support.ts";

const vectors = read("native/python/tests/platform_contract/specialist-golden.v1.json") as JsonObject;
const r = { ...(vectors["request"] as JsonObject), report: "a".repeat(64), revision: "a".repeat(40) };
assert.ok(isSpecialistRequest(r));
const golden = (vectors["cases"] as readonly JsonObject[])[0] as JsonObject;

test("the typed specialist reader keeps exact decimals and denies mismatched or unsupported responses", async () => {
  const now = Date.now();
  const field = { ...(golden["value"] as JsonObject), output_digest: "b".repeat(64) };
  const out = {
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
