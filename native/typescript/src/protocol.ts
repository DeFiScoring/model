/**
 * The messages between a client and a native DSI process, version 1, as in `migration/contracts/README.md` (#108): one line of
 * JSON each way. A message is data. It never carries an authorization that this package would judge.
 */
import { AdapterError, isCode, isKind, type Kind } from "./errors.ts";
import { canonical, digest, type Json, type JsonObject, parse } from "./json.ts";

export const MAX_LINE = 8 * 1024 * 1024;
export const MAX_DEADLINE_MS = 3_600_000;

export type Request = {
  readonly schema: "dsi.process-request.v1";
  readonly id: string;
  readonly command: string;
  /** The commit that the caller works with, or null. */
  readonly revision: string | null;
  readonly input: Json;
  readonly input_digest: string;
  readonly deadline_ms: number;
};
type Head = { readonly schema: "dsi.process-response.v1"; readonly id: string; readonly input_digest: string };
export type Response = Head &
  (
    | { readonly output: Json; readonly output_digest: string; readonly error: null }
    | { readonly output: null; readonly output_digest: null; readonly error: { readonly kind: Kind; readonly code: string } }
  );

const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/;
const DIGEST = /^[0-9a-f]{64}$/;
const REVISION = /^[0-9a-f]{40}$/;
const isId = (v: unknown): boolean => typeof v === "string" && v.length <= 128 && ID.test(v);
export const isDigest = (v: unknown): v is string => typeof v === "string" && DIGEST.test(v);

const isObject = (v: Json | undefined): v is JsonObject => typeof v === "object" && v !== null && !Array.isArray(v);
const hasExactly = (v: JsonObject, ...names: string[]): boolean =>
  Object.keys(v).length === names.length && names.every((n) => Object.hasOwn(v, n));

export async function isRequest(m: Json): Promise<boolean> {
  if (!isObject(m) || !hasExactly(m, "schema", "id", "command", "revision", "input", "input_digest", "deadline_ms")) return false;
  const { revision, deadline_ms: ms, input } = m;
  if (m["schema"] !== "dsi.process-request.v1" || !isId(m["id"]) || !isId(m["command"])) return false;
  if (revision !== null && !(typeof revision === "string" && REVISION.test(revision))) return false;
  if (typeof ms !== "number" || !Number.isInteger(ms) || ms < 1 || ms > MAX_DEADLINE_MS) return false;
  return input !== undefined && m["input_digest"] === (await digest(input));
}

export async function isResponse(m: Json): Promise<boolean> {
  if (!isObject(m) || !hasExactly(m, "schema", "id", "input_digest", "output", "output_digest", "error")) return false;
  const { output, error } = m;
  if (m["schema"] !== "dsi.process-response.v1" || !isId(m["id"]) || !isDigest(m["input_digest"])) return false;
  if (error === null) return output !== undefined && m["output_digest"] === (await digest(output));
  if (!isObject(error) || !hasExactly(error, "kind", "code") || !isKind(error["kind"]) || !isCode(error["code"])) return false;
  return output === null && m["output_digest"] === null;
}

const encoder = new TextEncoder();

/** The line of a message, with its end. */
export function encode(message: Request | Response): Uint8Array<ArrayBuffer> {
  const line = encoder.encode(`${canonical(message)}\n`);
  if (line.length > MAX_LINE) throw new AdapterError("usage", "message_too_large");
  return line;
}

export async function request(id: string, command: string, revision: string | null, input: Json, deadlineMs: number): Promise<Request> {
  const input_digest = await digest(input);
  const message: Request = { schema: "dsi.process-request.v1", id, command, revision, input, input_digest, deadline_ms: deadlineMs };
  if (!(await isRequest(message))) throw new AdapterError("usage", "invalid_process_request");
  return message;
}

/**
 * Takes everything that a process wrote and returns the output for this request. It must be one line with exactly the known
 * fields, the digest of its own output, and the ID and input digest of the request. Otherwise nobody may read its content.
 */
export async function answer(data: Uint8Array, to: Request): Promise<Json> {
  if (data.length === 0) throw new AdapterError("unavailable", "peer_gave_no_answer");
  const end = data.indexOf(10);
  if (end >= MAX_LINE || (end < 0 && data.length >= MAX_LINE)) throw new AdapterError("usage", "message_too_large");
  if (end < 0) throw new AdapterError("usage", "message_truncated");
  const message = parse(data.subarray(0, end));
  if (!(await isResponse(message))) throw new AdapterError("usage", "invalid_process_response");
  if (data.length > end + 1) throw new AdapterError("usage", "answer_repeated");
  const { id, input_digest, output, error } = message as Response;
  if (id !== to.id || input_digest !== to.input_digest) throw new AdapterError("usage", "answer_for_another_request");
  if (error !== null) throw new AdapterError(error.kind, error.code, "native");
  return output;
}
