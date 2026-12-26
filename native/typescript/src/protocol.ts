/**
 * The messages between a client and a native DSI process: one JSON document in each line, UTF-8, over standard input and output.
 *
 * DRAFT. #108 owns the wire contract. Until it is published, this is the version 0 that `native/go/internal/bridge` (#121)
 * and `dsi_eval/wire` of the evaluator (#124) use too. No other version is accepted. A message is data. It never carries an
 * authorization that this package would judge.
 */
import { AdapterError, isCode, isKind, type Kind } from "./errors.ts";
import { canonical, digest, type Json, type JsonObject, parse } from "./json.ts";

export const CALL = "dsi.process-call.v0";
export const CANCEL = "dsi.process-cancel.v0";
export const ANSWER = "dsi.process-answer.v0";

export interface Request {
  readonly schema: typeof CALL;
  readonly id: string;
  readonly method: string;
  /** The revision that the caller works with, for the record of the service. Empty when there is none. */
  readonly revision: string;
  readonly input_digest: string;
  readonly timeout_ms: number;
  readonly input: Json;
}

/** Only this package and the evaluator know it. A service that does not know it may end, and the client then says so. */
export interface Cancel {
  readonly schema: typeof CANCEL;
  readonly id: string;
}

interface Head {
  readonly schema: typeof ANSWER;
  readonly id: string;
  readonly input_digest: string;
}
export type Answer = (Head & { readonly result: Json }) | (Head & { readonly error: { readonly kind: Kind; readonly code: string } });

const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/;
const SHA256 = /^[0-9a-f]{64}$/;
const REVISION = /^(?:[0-9a-f]{40})?$/;
const METHOD = /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/;

export const isId = (v: unknown): v is string => typeof v === "string" && v.length <= 128 && ID.test(v);
export const isDigest = (v: unknown): v is string => typeof v === "string" && SHA256.test(v);
export const MAX_TIMEOUT_MS = 600_000;

export async function request(id: string, method: string, revision: string, input: Json, timeoutMs: number): Promise<Request> {
  if (!isId(id)) throw new AdapterError("usage", "request_id_invalid");
  if (method.length > 80 || !METHOD.test(method)) throw new AdapterError("usage", "method_name_invalid");
  if (!REVISION.test(revision)) throw new AdapterError("usage", "revision_invalid");
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > MAX_TIMEOUT_MS) throw new AdapterError("usage", "deadline_invalid");
  return { schema: CALL, id, method, revision, input_digest: await digest(input), timeout_ms: timeoutMs, input };
}

export const encode = (message: Request | Cancel): string => canonical({ ...message });

const isObject = (v: Json | undefined): v is JsonObject => typeof v === "object" && v !== null && !Array.isArray(v);
const malformed = () => new AdapterError("internal", "response_malformed");

/**
 * Reads the answer to one request. It must have the known version and exactly the known fields, and it must repeat the ID and
 * the input digest. Otherwise it is an answer to something else, and nobody may read its content.
 */
export function answer(line: string, to: Request, maxChars: number): Json {
  let message: Json;
  try {
    message = parse(line, { maxChars });
  } catch {
    throw malformed();
  }
  if (!isObject(message)) throw malformed();
  if (message["schema"] !== ANSWER) throw new AdapterError("drift", "protocol_version_unknown");
  const { id, input_digest, result, error } = message;
  const known = ["schema", "id", "input_digest", error === undefined ? "result" : "error"];
  if (Object.keys(message).length !== known.length || known.some((f) => !Object.hasOwn(message, f))) {
    throw new AdapterError("internal", "response_fields_unknown");
  }
  if (id !== to.id) throw new AdapterError("drift", "response_to_another_request");
  if (input_digest !== to.input_digest) throw new AdapterError("drift", "input_digest_mismatch");
  if (result !== undefined) return result;
  if (!isObject(error) || Object.keys(error).length !== 2 || !isKind(error["kind"]) || !isCode(error["code"])) {
    throw new AdapterError("internal", "response_error_malformed");
  }
  throw new AdapterError(error["kind"], error["code"], "native");
}

/** The request ID of an answer, to find its request. Null when the line is not an answer that anybody could wait for. */
export function idOf(line: string, maxChars: number): string | null {
  try {
    const message = parse(line, { maxChars });
    return isObject(message) && isId(message["id"]) ? message["id"] : null;
  } catch {
    return null;
  }
}
