import { AdapterError } from "./errors.ts";

export type Json = null | boolean | number | string | readonly Json[] | { readonly [key: string]: Json };
export type JsonObject = { readonly [key: string]: Json };

const refuse = (code: string): never => {
  throw new AdapterError("usage", code);
};

const NUMBER = /-?(?:0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?/y;
// biome-ignore lint/suspicious/noControlCharactersInRegex: JSON forbids raw control characters in a text, so this pattern has to name them.
const PLAIN = /[^"\\\u0000-\u001f]*/y;
const SHORT: Readonly<Record<string, string>> = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };

/**
 * Reads one JSON document strictly. `JSON.parse` keeps the last of two equal keys and rounds large integers without a word.
 * Here both are refused, so a digest never hides a changed value.
 */
export function parse(text: string, limits: { readonly maxChars?: number; readonly maxDepth?: number } = {}): Json {
  if (text.length > (limits.maxChars ?? 8 * 1024 * 1024)) refuse("document_too_large");
  const maxDepth = limits.maxDepth ?? 200;
  let at = 0;

  const space = () => {
    while (at < text.length && " \t\n\r".includes(text.charAt(at))) at++;
  };
  const expect = (c: string) => {
    if (text.charAt(at) !== c) refuse("malformed_json");
    at++;
  };
  const string = (): string => {
    expect('"');
    let out = "";
    for (;;) {
      PLAIN.lastIndex = at;
      const run = PLAIN.exec(text)?.[0] ?? "";
      out += run;
      at += run.length;
      const c = text.charAt(at++);
      if (c === '"') return out;
      if (c !== "\\") refuse("malformed_json");
      const e = text.charAt(at++);
      if (e === "u") {
        const hex = text.slice(at, at + 4);
        if (!/^[0-9a-fA-F]{4}$/.test(hex)) refuse("malformed_json");
        out += String.fromCharCode(Number.parseInt(hex, 16));
        at += 4;
      } else out += SHORT[e] ?? refuse("malformed_json");
    }
  };
  const number = (): number => {
    NUMBER.lastIndex = at;
    const m = NUMBER.exec(text);
    if (!m) return refuse("malformed_json");
    at += m[0].length;
    const value = Number(m[0]);
    if (!Number.isFinite(value)) refuse("non_finite_number");
    if (m[1] === undefined && m[2] === undefined && !Number.isSafeInteger(value)) refuse("unsafe_integer");
    return value;
  };
  const word = (literal: string, value: Json): Json => {
    if (!text.startsWith(literal, at)) refuse("malformed_json");
    at += literal.length;
    return value;
  };
  const list = (depth: number): Json[] => {
    const out: Json[] = [];
    at++;
    space();
    if (text.charAt(at) === "]") {
      at++;
      return out;
    }
    for (;;) {
      out.push(value(depth));
      if (text.charAt(at) === "]") {
        at++;
        return out;
      }
      expect(",");
    }
  };
  const object = (depth: number): JsonObject => {
    const out: Record<string, Json> = {};
    at++;
    space();
    if (text.charAt(at) === "}") {
      at++;
      return out;
    }
    for (;;) {
      space();
      const key = string();
      if (Object.hasOwn(out, key)) refuse("duplicate_key");
      space();
      expect(":");
      // defineProperty, because assignment to "__proto__" would change the prototype and lose the key.
      Object.defineProperty(out, key, { value: value(depth), enumerable: true, configurable: true, writable: true });
      if (text.charAt(at) === "}") {
        at++;
        return out;
      }
      expect(",");
    }
  };
  const value = (depth: number): Json => {
    if (depth > maxDepth) refuse("nested_too_deeply");
    space();
    const c = text.charAt(at);
    let out: Json;
    if (c === "{") out = object(depth + 1);
    else if (c === "[") out = list(depth + 1);
    else if (c === '"') out = string();
    else if (c === "t") out = word("true", true);
    else if (c === "f") out = word("false", false);
    else if (c === "n") out = word("null", null);
    else out = number();
    space();
    return out;
  };

  const out = value(0);
  if (at !== text.length) refuse("malformed_json");
  return out;
}

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/** The canonical bytes of DSI: sorted keys, no white space. It refuses what JSON would drop or change without a word. */
export function canonical(value: Json): string {
  if (value === null || typeof value === "boolean" || typeof value === "string") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return refuse("non_finite_number");
    return JSON.stringify(value);
  }
  if (Array.isArray(value))
    return `[${Array.from(value as readonly Json[], (v) => canonical(v === undefined ? refuse("unsupported_type") : v)).join(",")}]`;
  if (typeof value !== "object") return refuse("unsupported_type");
  const proto: unknown = Object.getPrototypeOf(value);
  if (proto !== Object.prototype && proto !== null) return refuse("unsupported_type");
  const object = value as JsonObject;
  const row = (k: string) => {
    const v = object[k];
    return `${JSON.stringify(k)}:${canonical(v === undefined ? refuse("unsupported_type") : v)}`;
  };
  return `{${Object.keys(object).sort(compare).map(row).join(",")}}`;
}

/**
 * Refuses whole numbers beyond 2^53 - 1. A number in this language is a double, so such a value has lost digits already.
 * `canonical()` cannot know that, so the client asks this before it sends anything. Large amounts travel as text.
 */
export function assertExactIntegers(value: Json): void {
  if (typeof value === "number" && Number.isInteger(value) && !Number.isSafeInteger(value)) refuse("unsafe_integer");
  if (value !== null && typeof value === "object") for (const v of Object.values(value)) assertExactIntegers(v);
}

const encoder = new TextEncoder();

export async function sha256(data: string | Uint8Array<ArrayBuffer>): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", typeof data === "string" ? encoder.encode(data) : data);
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
}

export const digest = (value: Json): Promise<string> => sha256(canonical(value));
