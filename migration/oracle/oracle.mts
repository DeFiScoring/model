// Calls exported functions of a frozen legacy checkout. One request and one answer per line, both JSON.
// It holds no logic of its own, and it goes away with the legacy code. Node runs it without a build step.
//
//   node oracle.mts CHECKOUT < requests.ndjson
//
// Request: { "module": "src/lib/canonical.mjs", "export": "digest", "args": [ARG, ...] }. Without "args" the answer is the exported value.
// ARG: any JSON value, or an object with one of these names:
//   $json TEXT: the text read by JSON.parse. $bytes BASE64: a buffer. $call REQUEST: the result of another call, which stays inside.
// Answer: { "result": VALUE } or { "error": { "kind", "code" } }.
import { resolve, sep } from "node:path";
import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";

type Call = { module: string; export: string; args?: unknown[] };
const root = resolve(process.argv[2] ?? "");
const BUILT_IN = ["node:crypto"];

async function run(call: Call): Promise<unknown> {
  const file = resolve(root, call.module);
  if (!BUILT_IN.includes(call.module) && !file.startsWith(root + sep)) throw new Error("outside_checkout");
  const module = await import(BUILT_IN.includes(call.module) ? call.module : pathToFileURL(file).href) as Record<string, unknown>;
  if (!Object.hasOwn(module, call.export)) throw new Error("no_such_export");
  const target = module[call.export];
  if (!call.args) return target;
  const args = [];
  for (const a of call.args) args.push(await decode(a));
  return await (target as (...args: unknown[]) => unknown)(...args);
}

async function decode(arg: unknown): Promise<unknown> {
  if (arg === null || typeof arg !== "object") return arg;
  if (Array.isArray(arg)) return Promise.all(arg.map(decode));
  const [name, ...more] = Object.keys(arg);
  const value = (arg as Record<string, unknown>)[name ?? ""];
  if (name === "$json" && !more.length) return JSON.parse(value as string) as unknown;
  if (name === "$bytes" && !more.length) return Buffer.from(value as string, "base64");
  if (name === "$call" && !more.length) return run(value as Call);
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(arg)) out[k] = await decode(v);
  return out;
}

for await (const line of createInterface({ input: process.stdin })) {
  let answer: object;
  try {
    answer = { result: (await run(JSON.parse(line) as Call)) ?? null };
  } catch (e) {
    const { kind, code, name, message } = e as { kind?: string; code?: string; name: string; message: string };
    answer = { error: { kind: kind ?? name, code: code ?? (message === "outside_checkout" || message === "no_such_export" ? message : "") } };
  }
  process.stdout.write(`${JSON.stringify(answer)}\n`);
}
