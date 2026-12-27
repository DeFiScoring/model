import { AdapterError } from "./errors.ts";

export type Json = null | boolean | number | string | readonly Json[] | { readonly [key: string]: Json };
export type JsonObject = { readonly [key: string]: Json };

const refuse = (code: string): never => {
  throw new AdapterError("usage", code);
};

const NUMBER = /-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/y;
// biome-ignore lint/suspicious/noControlCharactersInRegex: JSON forbids raw control characters in a text, so this pattern has to name them.
const PLAIN = /[^"\\\u0000-\u001f]*/y;
const SHORT: Readonly<Record<string, string>> = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };

const MAX_DEPTH = 64;
const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

function decode(data: Uint8Array): string {
  try {
    return decoder.decode(data);
  } catch {
    return refuse("invalid_utf8");
  }
}

/** One number, or a refusal when a double cannot hold what the text says. */
function exact(text: string): number {
  const digits = (text.split(/e/i)[0] ?? "").replace(/[-.]/g, "").replace(/^0+|0+$/g, "");
  const value = Number(text);
  if (!Number.isFinite(value) || (value === 0 && digits !== "")) return refuse("number_out_of_range");
  if (Number.isInteger(value) && !Number.isSafeInteger(value)) return refuse("unsafe_integer");
  if (digits.length > 17) return refuse("inexact_number");
  return value === 0 ? 0 : value;
}

/**
 * Reads one JSON document by the strict rules of `migration/contracts/README.md`. `JSON.parse` keeps the last of two equal
 * names and rounds large integers without a word. Here everything is refused that two languages could read in different ways.
 */
export function parse(data: string | Uint8Array): Json {
  const text = typeof data === "string" ? data : decode(data);
  if (text.startsWith("\ufeff")) refuse("byte_order_mark");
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
      if (c === '"') return out.isWellFormed() ? out : refuse("lone_surrogate");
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
    return exact(m[0]);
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
      if (Object.hasOwn(out, key)) refuse("duplicate_name");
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
    space();
    const c = text.charAt(at);
    if ((c === "{" || c === "[") && depth >= MAX_DEPTH) refuse("nested_too_deep");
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

/** The canonical text of DSI: names in the order of their UTF-16 code units, no white space. It refuses what `parse` refuses. */
export function canonical(value: Json): string {
  if (value === null || typeof value === "boolean") return String(value);
  if (typeof value === "string") return value.isWellFormed() ? JSON.stringify(value) : refuse("lone_surrogate");
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return refuse("number_out_of_range");
    // A whole number beyond 2^53 - 1 has lost digits already. Large amounts travel as text.
    return Number.isInteger(value) && !Number.isSafeInteger(value) ? refuse("unsafe_integer") : JSON.stringify(value);
  }
  if (Array.isArray(value))
    return `[${Array.from(value as readonly Json[], (v) => canonical(v === undefined ? refuse("not_json") : v)).join(",")}]`;
  if (typeof value !== "object") return refuse("not_json");
  const proto: unknown = Object.getPrototypeOf(value);
  if (proto !== Object.prototype && proto !== null) return refuse("not_json");
  const object = value as JsonObject;
  const row = (k: string) => {
    const v = object[k];
    return `${canonical(k)}:${canonical(v === undefined ? refuse("not_json") : v)}`;
  };
  return `{${Object.keys(object).sort(compare).map(row).join(",")}}`;
}

const encoder = new TextEncoder();

export async function sha256(data: string | Uint8Array<ArrayBuffer>): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", typeof data === "string" ? encoder.encode(data) : data);
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
}

export const digest = (value: Json): Promise<string> => sha256(canonical(value));
