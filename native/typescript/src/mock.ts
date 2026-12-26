/** A transport that nothing real stands behind. Tests and the request handler use it, and it says so in `kind`. */
import { AdapterError, type Kind } from "./errors.ts";
import { canonical, type Json } from "./json.ts";
import { ANSWER, type Cancel, type Request } from "./protocol.ts";
import type { Transport } from "./transport.ts";

export type Reply =
  { readonly output: Json } | { readonly error: { readonly kind: Kind; readonly code: string } } | { readonly line: string } | "never";

export class MockTransport implements Transport {
  readonly kind = "mock";
  readonly requests: Request[] = [];
  readonly cancelled: string[] = [];
  readonly #reply: (request: Request) => Reply | Promise<Reply>;
  #closed = false;

  constructor(reply: (request: Request) => Reply | Promise<Reply>) {
    this.#reply = reply;
  }

  async send(request: Request, signal: AbortSignal): Promise<string> {
    if (this.#closed) throw new AdapterError("unavailable", "transport_closed");
    this.requests.push(request);
    const reply = await this.#reply(request);
    if (reply === "never") return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason), { once: true }));
    if ("line" in reply) return reply.line;
    const head = { schema: ANSWER, id: request.id, input_digest: request.input_digest };
    return canonical("error" in reply ? { ...head, error: reply.error } : { ...head, result: reply.output });
  }

  cancel(message: Cancel): void {
    this.cancelled.push(message.id);
  }

  async close(): Promise<void> {
    this.#closed = true;
  }
}
