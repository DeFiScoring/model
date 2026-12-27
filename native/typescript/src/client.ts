import { AdapterError } from "./errors.ts";
import type { Json } from "./json.ts";
import { answer, type Request, request } from "./protocol.ts";
import type { Transport } from "./transport.ts";

/** What this package knows about a command: its name and the form of its input and output. Never how to compute it. */
export interface Command<I extends Json, O extends Json> {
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
  /** Calls at the same time. More are refused, because this package has no queue: Go owns scheduling (#122). */
  readonly maxInFlight?: number;
}

export class Client {
  readonly transportKind: Transport["kind"];
  readonly #transport: Transport;
  readonly #maxInFlight: number;
  #open = 0;
  #last = 0;

  constructor(options: ClientOptions) {
    this.#transport = options.transport;
    this.transportKind = options.transport.kind;
    this.#maxInFlight = options.maxInFlight ?? 8;
  }

  async call<I extends Json, O extends Json>(command: Command<I, O>, input: I, options: CallOptions): Promise<O> {
    if (options.signal?.aborted) throw new AdapterError("abstained", "cancelled");
    if (!command.input(input)) throw new AdapterError("usage", "input_form_invalid");
    if (this.#open >= this.#maxInFlight) throw new AdapterError("unavailable", "too_many_calls");
    this.#open++;
    try {
      const message = await request(`request.${++this.#last}`, command.name, options.revision ?? null, input, options.deadlineMs);
      const output = await answer(await this.#exchange(message, options.signal), message);
      if (!command.output(output)) throw new AdapterError("drift", "output_form_invalid");
      return output;
    } finally {
      this.#open--;
    }
  }

  async #exchange(message: Request, outer: AbortSignal | undefined): Promise<Uint8Array> {
    const stop = new AbortController();
    const cancelled = () => stop.abort(new AdapterError("abstained", "cancelled"));
    const timer = setTimeout(() => stop.abort(new AdapterError("unavailable", "deadline_exceeded")), message.deadline_ms);
    if (outer?.aborted) cancelled();
    else outer?.addEventListener("abort", cancelled, { once: true });
    // The caller gets an answer at the deadline even when a transport ignores the signal.
    const stopped = new Promise<never>((_, reject) => {
      if (stop.signal.aborted) reject(stop.signal.reason);
      else stop.signal.addEventListener("abort", () => reject(stop.signal.reason), { once: true });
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
}
