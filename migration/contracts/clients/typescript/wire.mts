// Canonical JSON, digests and the process protocol of DSI for TypeScript. It needs only the standard library of Node.
//
// Rust is the reference (native/rust/crates/dsi-contracts). Both are checked against migration/contracts/vectors.
// A message is never an authorization: signatures and permissions are checked by the Rust authority.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { isAbsolute } from "node:path";

export type Json = null | boolean | number | string | Json[] | { [name: string]: Json };
export type JsonObject = { [name: string]: Json };
export const EXIT = { failed: 1, usage: 2, refused: 3, drift: 4, abstained: 5, unavailable: 6, internal: 70 } as const;
export type Kind = keyof typeof EXIT;
export type MessageName = "process-request" | "process-response";
export type Handler = (command: string, input: Json) => Json | Promise<Json>;

export const MAX_LINE = 8 * 1024 * 1024;
export const MAX_DEADLINE_MS = 3_600_000;
const MAX_DEPTH = 64;

/** A failure with a kind, which selects the exit code, and a stable code without raw input. */
export class DsiError extends Error {
  readonly kind: Kind;
  readonly code: string;
  constructor(kind: Kind, code: string) {
    super(`${kind}:${code}`);
    this.kind = kind;
    this.code = code;
  }
}
const usage = (code: string): DsiError => new DsiError("usage", code);

const NUMBER = /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/y;
const STRING = /"(?:[^"\\\u0000-\u001f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"/y;
const LITERAL = /true|false|null/y;
const SPACE = /[ \t\r\n]*/y;

/** Reads one JSON document and refuses everything that another language could read in a different way. */
export function parse(data: Uint8Array): Json {
  if (data[0] === 0xef && data[1] === 0xbb && data[2] === 0xbf) throw usage("byte_order_mark");
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(data);
  } catch {
    throw usage("invalid_utf8");
  }
  let at = 0;
  const take = (p: RegExp): string | undefined => {
    p.lastIndex = at;
    const found = p.exec(text)?.[0];
    at += found?.length ?? 0;
    return found;
  };
  const next = (c: string): boolean => {
    take(SPACE);
    const found = text[at] === c;
    if (found) at += 1;
    return found;
  };
  const string = (): string => {
    const found = take(STRING);
    if (found === undefined) throw usage("malformed_json");
    const s = JSON.parse(found) as string;
    if (!s.isWellFormed()) throw usage("lone_surrogate");
    return s;
  };
  const value = (left: number): Json => {
    take(SPACE);
    const c = text[at];
    if (c === "[" || c === "{") {
      if (left === 0) throw usage("nested_too_deep");
      at += 1;
      return c === "[" ? array(left - 1) : object(left - 1);
    }
    if (c === '"') return string();
    const literal = take(LITERAL);
    if (literal !== undefined) return JSON.parse(literal) as Json;
    const n = take(NUMBER);
    if (n === undefined) throw usage("malformed_json");
    return exact(n);
  };
  const array = (left: number): Json => {
    const out: Json[] = [];
    if (next("]")) return out;
    for (;;) {
      out.push(value(left));
      if (next("]")) return out;
      if (!next(",")) throw usage("malformed_json");
    }
  };
  const object = (left: number): Json => {
    // A Map, because a plain object gives the name __proto__ a special meaning.
    const out = new Map<string, Json>();
    if (next("}")) return {};
    for (;;) {
      take(SPACE);
      const name = string();
      if (!next(":")) throw usage("malformed_json");
      const v = value(left);
      if (out.has(name)) throw usage("duplicate_name");
      out.set(name, v);
      if (next("}")) return Object.fromEntries(out);
      if (!next(",")) throw usage("malformed_json");
    }
  };
  const out = value(MAX_DEPTH);
  take(SPACE);
  if (at !== text.length) throw usage("malformed_json");
  return out;
}

function exact(text: string): number {
  const digits = (text.split(/e/i)[0] ?? "").replace(/[-.]/g, "").replace(/^0+|0+$/g, "");
  const n = Number(text);
  if (!Number.isFinite(n) || (n === 0 && digits !== "")) throw usage("number_out_of_range");
  if (Number.isInteger(n) && !Number.isSafeInteger(n)) throw usage("unsafe_integer");
  if (digits.length > 17) throw usage("inexact_number");
  return n === 0 ? 0 : n;
}

/** Deterministic JSON: names in the order of their UTF-16 code units, no space. */
export function canonical(value: Json): string {
  if (value === null || typeof value === "boolean") return String(value);
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw usage("number_out_of_range");
    if (Number.isInteger(value) && !Number.isSafeInteger(value)) throw usage("unsafe_integer");
    return JSON.stringify(value);
  }
  if (typeof value === "string") {
    if (!value.isWellFormed()) throw usage("lone_surrogate");
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return `[${Array.from(value, canonical).join(",")}]`;
  if (typeof value !== "object") throw usage("not_json");
  const names = Object.keys(value).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  return `{${names.map((k) => `${canonical(k)}:${canonical(value[k] as Json)}`).join(",")}}`;
}

export const sha256 = (data: string | Uint8Array): string => createHash("sha256").update(data).digest("hex");
/** The SHA-256 of the canonical JSON. */
export const digest = (value: Json): string => sha256(canonical(value));

/** Milliseconds since 1970 for a contract timestamp, or null. */
export function utcMillis(text: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z$/.test(text)) return null;
  const ms = Date.parse(text);
  return Number.isFinite(ms) && new Date(ms).toISOString() === (text.includes(".") ? text : text.replace("Z", ".000Z")) ? ms : null;
}

export const isInteger = (s: string): boolean => /^(?:0|-?[1-9][0-9]{0,77})$/.test(s);
export const isDecimal = (s: string): boolean => /^(?:0|-?[1-9][0-9]{0,77}|-?(?:0|[1-9][0-9]{0,77})\.[0-9]{0,77}[1-9])$/.test(s);
export const isUint256 = (s: string): boolean => isInteger(s) && BigInt(s) >= 0n && BigInt(s) < 2n ** 256n;

/** The bytes that a DSSE v1 signature covers. */
export const pae = (type: string, body: Uint8Array): Buffer => Buffer.concat([Buffer.from(`DSSEv1 ${Buffer.byteLength(type)} ${type} ${body.length} `), body]);

const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/;
const fits = (p: RegExp, v: Json | undefined): boolean => typeof v === "string" && v.length <= 128 && p.test(v);
const isObject = (v: Json | undefined): v is JsonObject => typeof v === "object" && v !== null && !Array.isArray(v);
const hasExactly = (v: JsonObject, names: string[]): boolean => Object.keys(v).length === names.length && names.every((n) => Object.hasOwn(v, n));

/** True when a value fits process-request.v1 or process-response.v1, with a digest that matches. */
export function isMessage(name: MessageName, m: Json): m is JsonObject {
  if (!isObject(m) || m["schema"] !== `dsi.${name}.v1` || !fits(ID, m["id"])) return false;
  if (name === "process-request") {
    const ms = m["deadline_ms"];
    return hasExactly(m, ["schema", "id", "command", "revision", "input", "input_digest", "deadline_ms"]) && fits(ID, m["command"])
      && (m["revision"] === null || fits(/^[0-9a-f]{40}$/, m["revision"])) && Number.isInteger(ms) && Number(ms) >= 1 && Number(ms) <= MAX_DEADLINE_MS
      && m["input_digest"] === digest(m["input"] as Json);
  }
  if (!hasExactly(m, ["schema", "id", "input_digest", "output", "output_digest", "error"]) || !fits(/^[0-9a-f]{64}$/, m["input_digest"])) return false;
  const e = m["error"] as Json;
  if (e === null) return m["output_digest"] === digest(m["output"] as Json);
  return isObject(e) && hasExactly(e, ["kind", "code"]) && typeof e["kind"] === "string" && Object.hasOwn(EXIT, e["kind"]) && fits(/^[a-z][a-z0-9_]{0,79}$/, e["code"])
    && m["output"] === null && m["output_digest"] === null;
}

const invalid = (name: MessageName): DsiError => usage(`invalid_${name.replace("-", "_")}`);

function line(name: MessageName, message: JsonObject): Buffer {
  if (!isMessage(name, message)) throw invalid(name);
  const data = Buffer.from(`${canonical(message)}\n`);
  if (data.length > MAX_LINE) throw usage("message_too_large");
  return data;
}

function read(name: MessageName, data: Buffer): JsonObject {
  const message = parse(data);
  if (!isMessage(name, message)) throw invalid(name);
  return message;
}

/** Lines with a limit. A line that is too long or has no end is an error. */
async function* lines(stream: AsyncIterable<Buffer>): AsyncGenerator<Buffer> {
  let held: Buffer[] = [];
  let size = 0;
  for await (let part of stream) {
    for (let end = part.indexOf(10); end >= 0; end = part.indexOf(10)) {
      if (size + end + 1 > MAX_LINE) throw usage("message_too_large");
      yield Buffer.concat([...held, part.subarray(0, end)]);
      held = [];
      size = 0;
      part = part.subarray(end + 1);
    }
    size += part.length;
    if (size >= MAX_LINE) throw usage("message_too_large");
    if (part.length) held.push(part);
  }
  if (size) throw usage("message_truncated");
}

/** Answers requests until the input ends. The first malformed message throws, because nothing after it can be trusted. */
export async function serve(input: AsyncIterable<Buffer>, write: (data: Buffer) => Promise<void>, handle: Handler): Promise<void> {
  const seen = new Set<Json>();
  for await (const data of lines(input)) {
    const request = read("process-request", data);
    const id = request["id"] as string;
    if (seen.has(id)) throw usage("request_repeated");
    seen.add(id);
    const base: JsonObject = { schema: "dsi.process-response.v1", id, input_digest: request["input_digest"] as string };
    let answer: Buffer;
    try {
      const output = await handle(request["command"] as string, request["input"] as Json);
      answer = line("process-response", { ...base, output, output_digest: digest(output), error: null });
    } catch (e) {
      const { kind, code } = e instanceof DsiError ? e : new DsiError("internal", "unexpected");
      answer = line("process-response", { ...base, output: null, output_digest: null, error: { kind, code } });
    }
    await write(answer);
  }
}

/** Starts a program by its path, sends one request and returns the output. The process group is stopped on every path. */
export async function call(program: string, args: string[], env: Record<string, string>, cwd: string, command: string, input: Json, deadline_ms: number, revision: string | null = null): Promise<Json> {
  const request: JsonObject = { schema: "dsi.process-request.v1", id: "request.one", command, revision, input, input_digest: digest(input), deadline_ms };
  const message = line("process-request", request);
  if (!isAbsolute(program)) throw usage("program_path_not_absolute");
  const child = spawn(program, args, { env, cwd, stdio: ["pipe", "pipe", "ignore"], detached: true });
  const stop = (): void => {
    try {
      if (child.pid !== undefined) process.kill(-child.pid, "SIGKILL");
    } catch {
      // The group has ended.
    }
  };
  let timer: NodeJS.Timeout | undefined;
  const parts: Buffer[] = [];
  const talk = new Promise<number | null>((resolve, reject) => {
    timer = setTimeout(() => { reject(new DsiError("unavailable", "deadline_exceeded")); }, deadline_ms);
    let size = 0;
    child.on("error", () => { reject(new DsiError("unavailable", "peer_not_started")); });
    child.on("close", resolve);
    child.stdout.on("data", (part: Buffer) => {
      parts.push(part);
      size += part.length;
      if (size > MAX_LINE) child.stdout.destroy();
    });
    // A peer that ends before it reads everything is judged by its answer.
    child.stdin.on("error", () => undefined);
    child.stdin.end(message);
  });
  let status: number | null;
  try {
    status = await talk;
  } finally {
    clearTimeout(timer);
    stop();
    child.stdin.destroy();
    child.stdout.destroy();
  }
  const data = Buffer.concat(parts);
  if (!data.length) throw new DsiError("unavailable", "peer_gave_no_answer");
  const end = data.indexOf(10);
  if (end >= MAX_LINE || (end < 0 && data.length >= MAX_LINE)) throw usage("message_too_large");
  if (end < 0) throw usage("message_truncated");
  const response = read("process-response", data.subarray(0, end));
  if (data.length > end + 1) throw usage("answer_repeated");
  if (response["id"] !== request["id"] || response["input_digest"] !== request["input_digest"]) throw usage("answer_for_another_request");
  if (status !== 0) throw new DsiError("unavailable", "peer_failed");
  const error = response["error"] as { kind: Kind; code: string } | null;
  if (error) throw new DsiError(error.kind, error.code);
  return response["output"] as Json;
}
