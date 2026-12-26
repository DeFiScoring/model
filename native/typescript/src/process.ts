/** Local transport: one native process, a list of arguments, no shell. The only file of this package that touches Node. */
import { type ChildProcessByStdio, spawn } from "node:child_process";
import type { Readable, Writable } from "node:stream";
import { StringDecoder } from "node:string_decoder";
import { AdapterError } from "./errors.ts";
import { type Cancel, encode, idOf, type Request } from "./protocol.ts";
import type { Transport } from "./transport.ts";

export interface ProcessOptions {
  /** Absolute path of the program, so that PATH does not decide what runs. */
  readonly program: string;
  readonly args?: readonly string[];
  readonly cwd?: string;
  /** The whole environment of the process. Nothing of the own environment is passed on unless it is named here. */
  readonly env?: Readonly<Record<string, string>>;
  readonly maxLineChars?: number;
  readonly maxRequestChars?: number;
  /** Time between the request to stop and the kill. */
  readonly graceMs?: number;
}

type Child = ChildProcessByStdio<Writable, Readable, null>;
interface Waiter {
  readonly resolve: (line: string) => void;
  readonly reject: (error: AdapterError) => void;
}

export class ProcessTransport implements Transport {
  readonly kind = "process";
  readonly #child: Child;
  readonly #waiting = new Map<string, Waiter>();
  readonly #given = new Set<string>();
  readonly #maxLine: number;
  readonly #maxRequest: number;
  readonly #grace: number;
  readonly #exited: Promise<void>;
  #buffer = "";
  #broken: AdapterError | null = null;

  constructor(options: ProcessOptions) {
    if (!options.program.startsWith("/")) throw new AdapterError("usage", "program_path_not_absolute");
    this.#maxLine = options.maxLineChars ?? 1024 * 1024;
    this.#maxRequest = options.maxRequestChars ?? 1024 * 1024;
    this.#grace = options.graceMs ?? 500;
    // Standard error is thrown away: it can hold private data, and nobody here may show it.
    this.#child = spawn(options.program, [...(options.args ?? [])], {
      shell: false,
      stdio: ["pipe", "pipe", "ignore"],
      env: { ...options.env },
      ...(options.cwd === undefined ? {} : { cwd: options.cwd }),
    });
    const decoder = new StringDecoder("utf8");
    this.#child.stdout.on("data", (chunk: Buffer) => this.#read(decoder.write(chunk)));
    // A process that no longer reads is of no use. "close" follows, after everything that it had already written is read.
    this.#child.stdin.on("error", () => this.#child.kill("SIGKILL"));
    this.#exited = new Promise((resolve) => {
      this.#child.once("error", () => {
        this.#break(new AdapterError("unavailable", "process_did_not_start"));
        resolve();
      });
      this.#child.once("close", () => {
        this.#break(new AdapterError("unavailable", "process_ended"));
        resolve();
      });
    });
  }

  #break(error: AdapterError): void {
    this.#broken ??= error;
    for (const w of this.#waiting.values()) w.reject(this.#broken);
    this.#waiting.clear();
  }

  #kill(error: AdapterError): void {
    this.#break(error);
    this.#child.kill("SIGKILL");
  }

  #read(text: string): void {
    if (this.#broken) return;
    this.#buffer += text;
    for (let end = this.#buffer.indexOf("\n"); end >= 0; end = this.#buffer.indexOf("\n")) {
      const line = this.#buffer.slice(0, end);
      this.#buffer = this.#buffer.slice(end + 1);
      if (line.length > this.#maxLine) this.#kill(new AdapterError("unavailable", "response_too_large"));
      else this.#deliver(line);
      if (this.#broken) return;
    }
    if (this.#buffer.length > this.#maxLine) this.#kill(new AdapterError("unavailable", "response_too_large"));
  }

  #deliver(line: string): void {
    const id = idOf(line, this.#maxLine);
    const waiter = id === null ? undefined : this.#waiting.get(id);
    if (id !== null && waiter) {
      this.#waiting.delete(id);
      waiter.resolve(line);
    } else if (id !== null && this.#given.has(id)) {
      this.#given.delete(id); // A late answer to a request that was cancelled.
    } else {
      // Output that belongs to nobody means that the two sides no longer agree. Going on could mix up answers.
      this.#kill(new AdapterError("internal", "unexpected_output"));
    }
  }

  send(request: Request, signal: AbortSignal): Promise<string> {
    if (this.#broken) return Promise.reject(this.#broken);
    const line = encode(request);
    if (line.length > this.#maxRequest) return Promise.reject(new AdapterError("usage", "request_too_large"));
    return new Promise<string>((resolve, reject) => {
      this.#waiting.set(request.id, { resolve, reject });
      signal.addEventListener(
        "abort",
        () => {
          if (!this.#waiting.delete(request.id)) return;
          this.#given.add(request.id);
          reject(signal.reason instanceof AdapterError ? signal.reason : new AdapterError("abstained", "cancelled"));
          // A process that does not answer a cancelled request in time is stuck. It ends, and with it everything it still does.
          setTimeout(() => {
            if (this.#given.has(request.id)) this.#kill(new AdapterError("unavailable", "process_did_not_stop"));
          }, this.#grace).unref();
        },
        { once: true },
      );
      this.#child.stdin.write(`${line}\n`);
    });
  }

  cancel(message: Cancel): void {
    if (!this.#broken && this.#waiting.has(message.id)) this.#child.stdin.write(`${encode(message)}\n`);
  }

  async close(): Promise<void> {
    this.#break(new AdapterError("unavailable", "transport_closed"));
    this.#child.stdin.end();
    const timer = setTimeout(() => this.#child.kill("SIGKILL"), this.#grace);
    await this.#exited;
    clearTimeout(timer);
  }
}
