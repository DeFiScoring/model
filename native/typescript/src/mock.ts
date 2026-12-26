/** A transport that nothing real stands behind. Tests and the request handler use it, and it says so in `kind`. */
import type { Kind } from "./errors.ts";
import { digest, type Json } from "./json.ts";
import { encode, type Request, type Response } from "./protocol.ts";
import type { Transport } from "./transport.ts";

export type Reply =
  { readonly output: Json } | { readonly error: { readonly kind: Kind; readonly code: string } } | { readonly text: string } | "never";

export class MockTransport implements Transport {
  readonly kind = "mock";
  readonly requests: Request[] = [];
  readonly #reply: (request: Request) => Reply | Promise<Reply>;

  constructor(reply: (request: Request) => Reply | Promise<Reply>) {
    this.#reply = reply;
  }

  async send(request: Request, signal: AbortSignal): Promise<Uint8Array> {
    this.requests.push(request);
    const reply = await this.#reply(request);
    if (reply === "never") return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason), { once: true }));
    if ("text" in reply) return new TextEncoder().encode(reply.text);
    const head = { schema: "dsi.process-response.v1", id: request.id, input_digest: request.input_digest } as const;
    const message: Response =
      "error" in reply
        ? { ...head, output: null, output_digest: null, error: reply.error }
        : { ...head, output: reply.output, output_digest: await digest(reply.output), error: null };
    return encode(message);
  }
}
