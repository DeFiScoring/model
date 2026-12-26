import { AdapterError } from "./errors.ts";
import { assertExactIntegers, type Json } from "./json.ts";
import { answer, CANCEL, type Request, request } from "./protocol.ts";
import type { Transport } from "./transport.ts";

/** What this package knows about an operation: its name and the form of its input and output. Never how to compute it. */
export interface Operation<I extends Json, O extends Json> {
  readonly name: string;
  readonly input: (value: Json) => value is I;
  readonly output: (value: Json) => value is O;
}

export interface CallOptions {
  readonly deadlineMs: number;
  readonly revision?: string;
  readonly signal?: AbortSignal;
}

export interface ClientOptions {
  readonly transport: Transport;
  readonly maxResponseChars?: number;
  /** Requests in flight. More are refused, because this package has no queue: Go owns scheduling (#122). */
  readonly maxInFlight?: number;
  /** Makes request IDs. A test passes its own. */
  readonly nextId?: () => string;
}

const counter = (): (() => string) => {
  let n = 0;
  return () => `request.${++n}`;
};

export class Client {
  readonly transportKind: Transport["kind"];
  readonly #transport: Transport;
  readonly #maxChars: number;
  readonly #maxInFlight: number;
  readonly #nextId: () => string;
  readonly #open = new Set<string>();

  constructor(options: ClientOptions) {
    this.#transport = options.transport;
    this.transportKind = options.transport.kind;
    this.#maxChars = options.maxResponseChars ?? 1024 * 1024;
    this.#maxInFlight = options.maxInFlight ?? 8;
    this.#nextId = options.nextId ?? counter();
  }

  async call<I extends Json, O extends Json>(operation: Operation<I, O>, input: I, options: CallOptions): Promise<O> {
    if (options.signal?.aborted) throw new AdapterError("abstained", "cancelled");
    assertExactIntegers(input);
    if (!operation.input(input)) throw new AdapterError("usage", "input_form_invalid");
    const id = this.#nextId();
    if (this.#open.has(id)) throw new AdapterError("usage", "request_id_in_use");
    if (this.#open.size >= this.#maxInFlight) throw new AdapterError("unavailable", "too_many_requests_in_flight");
    this.#open.add(id);
    try {
      const message = await request(id, operation.name, options.revision ?? "", input, options.deadlineMs);
      const output = answer(await this.#exchange(message, options.signal), message, this.#maxChars);
      if (!operation.output(output)) throw new AdapterError("drift", "output_form_invalid");
      return output;
    } finally {
      this.#open.delete(id);
    }
  }

  async #exchange(message: Request, outer: AbortSignal | undefined): Promise<string> {
    const stop = new AbortController();
    let reason: AdapterError | null = null;
    const end = (error: AdapterError) => {
      if (reason) return;
      reason = error;
      this.#transport.cancel({ schema: CANCEL, id: message.id });
      stop.abort(error);
    };
    const cancelled = () => end(new AdapterError("abstained", "cancelled"));
    const timer = setTimeout(() => end(new AdapterError("unavailable", "deadline_exceeded")), message.timeout_ms);
    if (outer?.aborted) cancelled();
    else outer?.addEventListener("abort", cancelled, { once: true });
    // The caller gets an answer at the deadline even when a transport ignores the signal.
    const stopped = new Promise<never>((_, reject) => {
      const fail = () => reject(reason ?? new AdapterError("internal", "stopped_without_a_reason"));
      if (stop.signal.aborted) fail();
      else stop.signal.addEventListener("abort", fail, { once: true });
    });
    try {
      return await Promise.race([stopped, stop.signal.aborted ? stopped : this.#transport.send(message, stop.signal)]);
    } catch (error) {
      if (error instanceof AdapterError) throw error;
      throw new AdapterError("internal", "transport_failed");
    } finally {
      clearTimeout(timer);
      outer?.removeEventListener("abort", cancelled);
    }
  }

  close(): Promise<void> {
    return this.#transport.close();
  }
}
