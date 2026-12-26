/**
 * A request handler in the form that Workers use: `fetch(request)` with the standard Request and Response.
 *
 * MOCK ONLY. It refuses a client with a real transport, it opens no port, and there is no deployment file. The product map
 * (`compat/int-map.v1.json`) knows Workers, so this shows how one could sit in front of the client. It decides nothing about
 * permission: it hands the caller's proof to `authenticate`, and without that function it refuses every request.
 */
import type { Client, Operation } from "./client.ts";
import { AdapterError, type Kind } from "./errors.ts";
import { canonical, type Json, parse } from "./json.ts";

const STATUS: Readonly<Record<Kind, number>> = {
  failed: 422,
  usage: 400,
  refused: 403,
  drift: 409,
  abstained: 422,
  unavailable: 503,
  internal: 500,
};

export interface HandlerOptions {
  readonly client: Client;
  // biome-ignore lint/suspicious/noExplicitAny: the operations of one table have different types, and each one checks its own input and output.
  readonly operations: readonly Operation<any, any>[];
  /** Asks the native authority whether this proof is good for this operation. It never throws the proof into a message. */
  readonly authenticate?: (proof: string, operation: string) => Promise<boolean>;
  readonly deadlineMs: number;
  readonly maxBodyBytes?: number;
}

const HEADERS = {
  "content-type": "application/json",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
  "x-dsi-mode": "mock",
};
const reply = (status: number, body: Json) => new Response(canonical(body), { status, headers: HEADERS });
const refusal = (status: number, code: string) => reply(status, { error: code });

async function readBody(request: Request, limit: number): Promise<string> {
  const chunks: Uint8Array[] = [];
  let size = 0;
  const reader = request.body?.getReader();
  for (;;) {
    const part = await reader?.read();
    if (!part || part.done) break;
    size += part.value.byteLength;
    // The length in the header is only a claim, so the bytes count.
    if (size > limit) {
      await reader?.cancel();
      throw new AdapterError("usage", "document_too_large");
    }
    chunks.push(part.value);
  }
  const all = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) {
    all.set(c, at);
    at += c.byteLength;
  }
  try {
    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(all);
  } catch {
    throw new AdapterError("usage", "not_utf8");
  }
}

export function handler(options: HandlerOptions): { fetch(request: Request): Promise<Response> } {
  if (options.client.transportKind !== "mock") throw new AdapterError("refused", "handler_is_mock_only");
  const operations = new Map(options.operations.map((o) => [`/v0/${o.name}`, o]));
  const { authenticate } = options;
  return {
    async fetch(request) {
      try {
        const operation = operations.get(new URL(request.url).pathname);
        if (!operation) return refusal(404, "operation_unknown");
        if (request.method !== "POST") return refusal(405, "method_not_allowed");
        const proof = /^Bearer ([\x21-\x7e]{1,4096})$/.exec(request.headers.get("authorization") ?? "")?.[1];
        if (!authenticate || !proof) return refusal(401, "not_authenticated");
        if ((await authenticate(proof, operation.name)) !== true) return refusal(403, "not_allowed");
        if (request.headers.get("content-type")?.split(";")[0]?.trim().toLowerCase() !== "application/json") {
          return refusal(415, "content_type_not_json");
        }
        const input = parse(await readBody(request, options.maxBodyBytes ?? 256 * 1024));
        const output: Json = await options.client.call(operation, input, { deadlineMs: options.deadlineMs, signal: request.signal });
        return reply(200, { mode: "mock", output });
      } catch (error) {
        // An unknown error can hold anything, so only its class leaves.
        if (error instanceof AdapterError) return refusal(STATUS[error.kind], error.code);
        return refusal(500, "internal");
      }
    },
  };
}
