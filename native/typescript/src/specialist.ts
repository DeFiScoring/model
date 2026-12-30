import type { CallOptions, Client, Command } from "./client.ts";
import { AdapterError } from "./errors.ts";
import { digest, type Json, type JsonObject } from "./json.ts";
import { isDigest } from "./protocol.ts";

const REQUEST = "dsi.platform-specialist-request.v1";
const RESULT = "dsi.platform-specialist-result.v1";
const SCOPED_REQUEST = "dsi.platform-specialist-scoped-request.v1";
const SCOPED_RESULT = "dsi.platform-specialist-scoped-result.v1";
const CHAIN = "eip155:1";
const FAMILY = "depth-under-stress";
const METHOD = "liquidity.constant_product";
const UNIT = "reserve_out_raw_units";
const MAX_AGE_MS = 900_000;
const objectId = (v: Json | undefined): v is string => typeof v === "string" && /^[0-9a-f]{40}(?![\s\S])/.test(v);
const millis = (v: Json | undefined): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const only = (v: Json | undefined, ...keys: string[]): v is JsonObject =>
  v !== null &&
  typeof v === "object" &&
  !Array.isArray(v) &&
  Object.keys(v).length === keys.length &&
  keys.every((k) => Object.hasOwn(v, k));

export type SpecialistRequest = {
  readonly schema: typeof REQUEST;
  readonly report: string;
  readonly revision: string;
  readonly audience: "public";
  readonly chain_id: typeof CHAIN;
  readonly max_age_ms: number;
};

type Field = {
  readonly field: "amount_out";
  readonly decimal: string;
  readonly unit: typeof UNIT;
  readonly output_digest: string;
};

type Scope = {
  readonly schema: typeof RESULT;
  readonly request: string;
  readonly report: string;
  readonly revision: string;
  readonly audience: "public";
  readonly chain_id: typeof CHAIN;
  readonly as_of_ms: number;
  readonly issued_at_ms: number;
  readonly expires_at_ms: number;
  readonly profile: { readonly id: string; readonly version: string; readonly digest: string };
  readonly family: typeof FAMILY;
  readonly data: "synthetic";
  readonly use: "development_only";
  readonly basis: "scenario";
  readonly method: typeof METHOD;
  readonly method_version: "1";
  readonly engine_digest: string;
  readonly receipt_digest: string;
  readonly source: { readonly kind: "synthetic_cohort"; readonly digest: string };
};

export type SpecialistResult = Scope &
  (
    | { readonly status: "supported"; readonly reason: null; readonly value: Field }
    | { readonly status: "abstained"; readonly reason: "calculation_incomplete" | "report_abstained"; readonly value: null }
  );

export function isSpecialistRequest(v: Json): v is SpecialistRequest {
  return (
    only(v, "schema", "report", "revision", "audience", "chain_id", "max_age_ms") &&
    v["schema"] === REQUEST &&
    isDigest(v["report"]) &&
    objectId(v["revision"]) &&
    v["audience"] === "public" &&
    v["chain_id"] === CHAIN &&
    millis(v["max_age_ms"]) &&
    v["max_age_ms"] > 0 &&
    v["max_age_ms"] <= MAX_AGE_MS
  );
}

function isField(v: Json | undefined): v is Field {
  return (
    only(v, "field", "decimal", "unit", "output_digest") &&
    v["field"] === "amount_out" &&
    v["unit"] === UNIT &&
    typeof v["decimal"] === "string" &&
    /^(?:0|[1-9][0-9]{0,77})(?![\s\S])/.test(v["decimal"]) &&
    isDigest(v["output_digest"])
  );
}

export function isSpecialistResult(v: Json): v is SpecialistResult {
  if (
    !only(
      v,
      "schema",
      "request",
      "report",
      "revision",
      "audience",
      "chain_id",
      "as_of_ms",
      "issued_at_ms",
      "expires_at_ms",
      "profile",
      "family",
      "data",
      "use",
      "status",
      "reason",
      "basis",
      "method",
      "method_version",
      "engine_digest",
      "receipt_digest",
      "source",
      "value",
    )
  )
    return false;
  const p = v["profile"];
  const s = v["source"];
  const asOf = v["as_of_ms"];
  const issued = v["issued_at_ms"];
  const expires = v["expires_at_ms"];
  return (
    v["schema"] === RESULT &&
    isDigest(v["request"]) &&
    isDigest(v["report"]) &&
    objectId(v["revision"]) &&
    v["audience"] === "public" &&
    v["chain_id"] === CHAIN &&
    v["family"] === FAMILY &&
    v["data"] === "synthetic" &&
    v["use"] === "development_only" &&
    v["basis"] === "scenario" &&
    v["method"] === METHOD &&
    v["method_version"] === "1" &&
    millis(asOf) &&
    millis(issued) &&
    millis(expires) &&
    asOf <= issued &&
    issued < expires &&
    expires - asOf <= MAX_AGE_MS &&
    only(p, "id", "version", "digest") &&
    typeof p["id"] === "string" &&
    /^[a-z][a-z0-9-]{0,62}(?![\s\S])/.test(p["id"]) &&
    typeof p["version"] === "string" &&
    /^[0-9]+\.[0-9]+\.[0-9]+(?![\s\S])/.test(p["version"]) &&
    isDigest(p["digest"]) &&
    isDigest(v["engine_digest"]) &&
    isDigest(v["receipt_digest"]) &&
    only(s, "kind", "digest") &&
    s["kind"] === "synthetic_cohort" &&
    isDigest(s["digest"]) &&
    (v["status"] === "supported"
      ? v["reason"] === null && isField(v["value"])
      : v["status"] === "abstained" &&
        (v["reason"] === "calculation_incomplete" || v["reason"] === "report_abstained") &&
        v["value"] === null)
  );
}

const command: Command<SpecialistRequest, SpecialistResult> = {
  name: "platform.specialist",
  input: isSpecialistRequest,
  output: isSpecialistResult,
};

function revisionFor(request: SpecialistRequest, options: CallOptions): CallOptions {
  if (options.revision !== undefined && options.revision !== request.revision) throw new AdapterError("drift", "revision_changed");
  return { ...options, revision: request.revision };
}

function checkBinding(out: SpecialistResult, request: SpecialistRequest, expected: string): void {
  if (
    out.request !== expected ||
    out.report !== request.report ||
    out.revision !== request.revision ||
    out.chain_id !== request.chain_id ||
    out.audience !== request.audience
  )
    throw new AdapterError("drift", "result_for_another_request");
  if (out.expires_at_ms - out.as_of_ms > request.max_age_ms) throw new AdapterError("drift", "result_lives_too_long");
  const now = Date.now();
  if (now >= out.expires_at_ms || out.issued_at_ms > now + 5_000) throw new AdapterError("drift", "stale_report");
}

/** The offline adapter only accepts the response belonging to this public request and current time. */
export async function readSpecialist(client: Client, input: SpecialistRequest, options: CallOptions): Promise<SpecialistResult> {
  const request = { ...input };
  const callOptions = revisionFor(request, options);
  const expected = await digest(request);
  const out = await client.call(command, request, callOptions);
  checkBinding(out, request, expected);
  return out;
}

type AccountScope = {
  readonly account: string;
  readonly release: string;
  readonly notice: string;
};

export type ScopedSpecialistRequest = AccountScope & {
  readonly schema: typeof SCOPED_REQUEST;
  readonly projection: SpecialistRequest;
};

export type ScopedSpecialistResult = AccountScope & {
  readonly schema: typeof SCOPED_RESULT;
  readonly request: string;
  readonly approval_digest: string;
  readonly expires_at_ms: number;
  readonly projection: SpecialistResult;
};

function isAccountScope(v: JsonObject): boolean {
  const account = v["account"];
  const release = v["release"];
  return (
    typeof account === "string" &&
    /^[a-z][a-z0-9_-]{0,62}(?![\s\S])/.test(account) &&
    typeof release === "string" &&
    /^[1-9][0-9]{0,14}:[0-9a-f]{64}(?![\s\S])/.test(release) &&
    isDigest(v["notice"])
  );
}

export function isScopedSpecialistRequest(v: Json): v is ScopedSpecialistRequest {
  return (
    only(v, "schema", "account", "release", "notice", "projection") &&
    v["schema"] === SCOPED_REQUEST &&
    isAccountScope(v) &&
    v["projection"] !== undefined &&
    isSpecialistRequest(v["projection"])
  );
}

export function isScopedSpecialistResult(v: Json): v is ScopedSpecialistResult {
  if (!only(v, "schema", "request", "account", "release", "notice", "approval_digest", "expires_at_ms", "projection")) return false;
  const expires = v["expires_at_ms"];
  const projection = v["projection"];
  return (
    v["schema"] === SCOPED_RESULT &&
    isAccountScope(v) &&
    isDigest(v["request"]) &&
    isDigest(v["approval_digest"]) &&
    millis(expires) &&
    projection !== undefined &&
    isSpecialistResult(projection) &&
    projection.issued_at_ms < expires &&
    expires <= projection.expires_at_ms
  );
}

const scopedCommand: Command<ScopedSpecialistRequest, ScopedSpecialistResult> = {
  name: "platform.specialist.scoped",
  input: isScopedSpecialistRequest,
  output: isScopedSpecialistResult,
};

/** The trusted peer authorizes the scope. The client checks that it echoed the exact account and release. */
export async function readScopedSpecialist(
  client: Client,
  input: ScopedSpecialistRequest,
  options: CallOptions,
): Promise<ScopedSpecialistResult> {
  const request = { ...input, projection: { ...input.projection } };
  const callOptions = revisionFor(request.projection, options);
  const [expected, inner] = await Promise.all([digest(request), digest(request.projection)]);
  const out = await client.call(scopedCommand, request, callOptions);
  if (out.request !== expected || out.account !== request.account || out.release !== request.release || out.notice !== request.notice)
    throw new AdapterError("drift", "result_for_another_request");
  checkBinding(out.projection, request.projection, inner);
  if (Date.now() >= out.expires_at_ms) throw new AdapterError("drift", "stale_report");
  return out;
}
