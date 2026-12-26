import type { Cancel, Request } from "./protocol.ts";

/** Moves lines. It proves nothing about who is at the other end, and it never retries. */
export interface Transport {
  /** "mock": nothing real answers. The adapters for a request handler accept only this kind. */
  readonly kind: "process" | "mock";
  /** Sends one request and returns the line that answers it. It ends with an AdapterError when the signal stops it. */
  send(request: Request, signal: AbortSignal): Promise<string>;
  cancel(message: Cancel): void;
  close(): Promise<void>;
}
