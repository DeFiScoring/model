// What the three programs share: jobs come as one JSON text on stdin, answers go as one JSON text to stdout.
import { createHash } from "node:crypto";
import { pathToFileURL } from "node:url";

/** An exported function of a pinned website module. The website is JavaScript without types, so nothing is assumed about its answer. */
// biome-ignore lint/suspicious/noExplicitAny: the pinned modules have no types.
export type Untyped = any;
export type Job = readonly [kind: string, input: Untyped];
export type Handler = (input: Untyped) => unknown;

const folder = process.argv[2];
if (!folder) throw new Error("usage: PROGRAM FOLDER");
/** The folder with the pinned website files, which Python has checked against their digests. */
export const ROOT_URL = pathToFileURL(folder).href;

export const load = (path: string): Promise<Untyped> => import(`${ROOT_URL}/${path}`);

export async function readJobs(): Promise<Untyped> {
  let text = "";
  for await (const chunk of process.stdin.setEncoding("utf8")) text += chunk;
  return JSON.parse(text);
}

/** Runs every job in order. A failed job is an answer too, and only the start of its message is kept. */
export async function answer(handlers: ReadonlyMap<string, Handler>): Promise<void> {
  const out: unknown[] = [];
  for (const [kind, input] of (await readJobs()) as Job[]) {
    try {
      const run = handlers.get(kind);
      if (!run) throw new Error("unknown job");
      out.push({ ok: await run(input) });
    } catch (error) {
      out.push({ error: String(error instanceof Error ? error.message : error).slice(0, 200) });
    }
  }
  process.stdout.write(JSON.stringify(out));
}

/** Packages of the website are not installed here. The pinned code needs only a plain hash from them. */
export function provideHash(): void {
  Object.assign(globalThis, { __sha256: (bytes: Uint8Array) => new Uint8Array(createHash("sha256").update(bytes).digest()) });
}
