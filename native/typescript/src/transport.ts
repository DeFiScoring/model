import type { Request } from "./protocol.ts";

/** Carries one request to one peer. It proves nothing about who answers, and it never retries. */
export interface Transport {
  /** "mock": nothing real answers. The request handler accepts only this kind. */
  readonly kind: "process" | "mock";
  /** Everything that the peer wrote. When the signal stops it, it stops the peer too and rejects with the reason of the signal. */
  send(request: Request, signal: AbortSignal): Promise<Uint8Array>;
}
