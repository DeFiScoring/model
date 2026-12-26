// Checks the TypeScript client against the shared vectors, and lets it talk to programs in other languages.
//
//   client.mts verify VECTORS | client.mts serve | client.mts call COMMAND INPUT DEADLINE_MS PROGRAM [ARG...]
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { isDeepStrictEqual } from "node:util";
import * as wire from "./wire.mts";
import type { Json, MessageName } from "./wire.mts";

type Document = { name: string; text: string; base64: string; strict: string | null; canonical: string; digest: string };
type Signed = { payload_type: string; pae_base64: string };

function refusal(data: Uint8Array): string | null {
  try {
    wire.parse(data);
    return null;
  } catch (e) {
    if (e instanceof wire.DsiError) return e.code;
    throw e;
  }
}

function verify(folder: string): number {
  let checks = 0;
  let wrong = 0;
  const same = (name: string, got: unknown, want: unknown): void => {
    checks += 1;
    if (isDeepStrictEqual(got, want)) return;
    wrong += 1;
    console.log(`differs: ${name}`);
  };
  const load = <T,>(name: string): T => JSON.parse(readFileSync(join(folder, `${name}.v1.json`), "utf8")) as T;
  const documents = load<{ accepted: Document[]; refused: Document[] }>("documents");
  for (const d of documents.accepted) {
    const data = Buffer.from(d.text);
    same(`document ${d.name} refusal`, refusal(data), d.strict);
    if (d.strict !== null) continue;
    const value = wire.parse(data);
    same(`document ${d.name}`, [wire.canonical(value), wire.digest(value)], [d.canonical, d.digest]);
  }
  for (const d of documents.refused) same(`document ${d.name}`, refusal(Buffer.from(d.base64, "base64")), d.strict);
  for (const t of load<{ cases: { text: string; millis: number | null }[] }>("times").cases) same(`time ${t.text}`, wire.utcMillis(t.text), t.millis);
  for (const e of load<{ cases: { text: string; integer_string: boolean; decimal_string: boolean; uint256: boolean }[] }>("exact").cases) {
    same(`amount ${e.text}`, [wire.isInteger(e.text), wire.isDecimal(e.text), wire.isUint256(e.text)], [e.integer_string, e.decimal_string, e.uint256]);
  }
  const signed = load<Signed & { cases: (Signed & { statement: Json })[]; other_type: Signed }>("signatures");
  let body = Buffer.alloc(0);
  for (const c of signed.cases) {
    body = Buffer.from(wire.canonical(c.statement));
    same("signed bytes", wire.pae(signed.payload_type, body).toString("base64"), c.pae_base64);
  }
  same("signed bytes of another type", wire.pae(signed.other_type.payload_type, body).toString("base64"), signed.other_type.pae_base64);
  for (const m of load<{ cases: { message: MessageName; name: string; value: Json; problems: string[] }[] }>("messages").cases) {
    same(`message ${m.message} ${m.name}`, wire.isMessage(m.message, m.value), !m.problems.length);
  }
  console.log(`typescript: ${String(checks)} checks, ${String(wrong)} differ`);
  return wrong ? 1 : 0;
}

async function answer(command: string, input: Json): Promise<Json> {
  const fields = input as { text?: Json; ms?: number } | null;
  if (command === "echo") return input;
  if (command === "canonical.digest") {
    if (typeof fields?.text !== "string") throw new wire.DsiError("usage", "text_required");
    const value = wire.parse(Buffer.from(fields.text));
    return { canonical: wire.canonical(value), digest: wire.digest(value) };
  }
  if (command === "refuse") throw new wire.DsiError("refused", "not_allowed");
  if (command === "wait") {
    await new Promise((resolve) => { setTimeout(resolve, fields?.ms); });
    return null;
  }
  throw new wire.DsiError("usage", "unknown_command");
}

const write = (data: Buffer): Promise<void> => new Promise((resolve, reject) => { process.stdout.write(data, (e) => { if (e) reject(e); else resolve(); }); });

async function main([action, first, input, deadline, program, ...args]: string[]): Promise<number> {
  if (action === "verify" && first !== undefined) return verify(first);
  if (action === "serve") {
    await wire.serve(process.stdin, write, answer);
    return 0;
  }
  if (action !== "call" || first === undefined || input === undefined || program === undefined) throw new wire.DsiError("usage", "usage");
  const output = await wire.call(program, args, { PATH: process.env["PATH"] ?? "" }, "/", first, wire.parse(Buffer.from(input)), Number(deadline));
  await write(Buffer.from(`${wire.canonical(output)}\n`));
  return 0;
}

try {
  process.exitCode = await main(process.argv.slice(2));
} catch (e) {
  const error = e instanceof wire.DsiError ? e : new wire.DsiError("internal", "unexpected");
  process.stderr.write(`${error.message}\n`);
  process.exitCode = wire.EXIT[error.kind];
}
