/** Transport to local programs: one process for each request, a list of arguments, no shell. The only file of this package that touches Node. */
import { spawn } from "node:child_process";
import { AdapterError } from "./errors.ts";
import { encode, MAX_LINE, type Request } from "./protocol.ts";
import type { Transport } from "./transport.ts";

export interface ProcessOptions {
  /** Absolute path of the program, so that PATH does not decide what runs. */
  readonly program: string;
  readonly args?: readonly string[];
  readonly cwd?: string;
  /** The whole environment of the process. Nothing of the own environment is passed on unless it is named here. */
  readonly env?: Readonly<Record<string, string>>;
}

export class ProcessTransport implements Transport {
  readonly kind = "process";
  readonly #options: ProcessOptions;

  constructor(options: ProcessOptions) {
    if (!options.program.startsWith("/")) throw new AdapterError("usage", "program_path_not_absolute");
    this.#options = options;
  }

  async send(request: Request, signal: AbortSignal): Promise<Uint8Array> {
    const line = encode(request);
    signal.throwIfAborted();
    const { program, args = [], cwd = "/", env = {} } = this.#options;
    // Standard error is thrown away: it can hold private data. "detached" gives the process a group of its own.
    const child = spawn(program, [...args], { shell: false, detached: true, stdio: ["pipe", "pipe", "ignore"], cwd, env: { ...env } });
    const stop = () => {
      try {
        if (child.pid !== undefined) process.kill(-child.pid, "SIGKILL");
      } catch {
        // The group has ended.
      }
    };
    const parts: Uint8Array[] = [];
    let size = 0;
    let aborted = () => {};
    try {
      const status = await new Promise<number | null>((resolve, reject) => {
        aborted = () => reject(signal.reason);
        signal.addEventListener("abort", aborted, { once: true });
        child.once("error", () => reject(new AdapterError("unavailable", "peer_not_started")));
        child.once("close", resolve);
        child.stdout.on("data", (part: Uint8Array) => {
          parts.push(part);
          size += part.length;
          // More than one line can hold. What is there already is enough to say what is wrong.
          if (size > MAX_LINE) resolve(0);
        });
        // A process that ends before it reads everything is judged by its answer.
        child.stdin.on("error", () => {});
        child.stdin.end(line);
      });
      const data = Buffer.concat(parts);
      if (status !== 0 && data.length > 0) throw new AdapterError("unavailable", "peer_failed");
      return data;
    } finally {
      signal.removeEventListener("abort", aborted);
      stop();
      child.stdin.destroy();
      child.stdout.destroy();
    }
  }
}
