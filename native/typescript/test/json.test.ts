import assert from "node:assert/strict";
import { test } from "node:test";
import { canonical, digest, type Json, type JsonObject, parse } from "../src/index.ts";
import { read, refused } from "./support.ts";

test("every shared vector gives the same bytes and the same digest", async () => {
  const cases = (read("native/python/eval/tests/vectors/canonical.v1.json") as JsonObject)["cases"] as readonly JsonObject[];
  assert.ok(cases.length > 30);
  for (const c of cases) {
    const value = parse(c["json"] as string);
    assert.equal(canonical(value), c["canonical"], String(c["name"]));
    assert.equal(await digest(value), c["digest"], String(c["name"]));
  }
});

test("a document is read strictly", async () => {
  for (const [text, code] of [
    ['{"a":1,"a":2}', "duplicate_key"],
    ['{"a":1,"\\u0061":2}', "duplicate_key"],
    ['{"__proto__":1,"__proto__":2}', "duplicate_key"],
    ["9007199254740992", "unsafe_integer"],
    ["-9007199254740993", "unsafe_integer"],
    ["1e999", "non_finite_number"],
    ["NaN", "malformed_json"],
    ["01", "malformed_json"],
    ["1.", "malformed_json"],
    ["+1", "malformed_json"],
    ["[1,]", "malformed_json"],
    ["[,1]", "malformed_json"],
    ['{"a":1,}', "malformed_json"],
    ["{a:1}", "malformed_json"],
    ['"\n"', "malformed_json"],
    ['"\\x41"', "malformed_json"],
    ['"\\u12"', "malformed_json"],
    ['"abc', "malformed_json"],
    ["1 2", "malformed_json"],
    ["", "malformed_json"],
    ["\u00a01", "malformed_json"],
    ["nul", "malformed_json"],
    ["[".repeat(100_000), "nested_too_deeply"],
  ] as const) {
    await refused(code, () => parse(text));
  }
  await refused("document_too_large", () => parse("[1,2]", { maxChars: 3 }));
});

test("it agrees with JSON.parse on everything that both accept", () => {
  let seed = 7;
  const next = (n: number) => {
    seed = (Math.imul(seed, 1103515245) + 12345) >>> 0;
    return Math.floor((seed / 2 ** 32) * n);
  };
  const make = (depth: number): Json => {
    const kind = next(depth > 3 ? 5 : 7);
    if (kind === 0) return null;
    if (kind === 1) return next(2) === 0;
    if (kind === 2) return next(2 ** 31) - 2 ** 30;
    if (kind === 3) return (next(2 ** 31) / (next(1000) + 1)) * 10 ** (next(24) - 20);
    if (kind === 4)
      return Array.from({ length: next(6) }, () => String.fromCharCode([next(128), 0xd800 + next(2048), 0x2028][next(3)] ?? 0)).join("");
    if (kind === 5) return Array.from({ length: next(5) }, () => make(depth + 1));
    return Object.fromEntries(Array.from({ length: next(5) }, () => [`k${next(9)}`, make(depth + 1)]));
  };
  for (let i = 0; i < 3000; i++) {
    const text = JSON.stringify(make(0), null, next(3));
    assert.deepEqual(parse(text), JSON.parse(text));
  }
});

test("a key named __proto__ stays a key", () => {
  const value = parse('{"__proto__":{"admin":true}}');
  assert.deepEqual(Object.keys(value as object), ["__proto__"]);
  assert.equal(({} as Record<string, unknown>)["admin"], undefined);
  assert.equal(canonical(value), '{"__proto__":{"admin":true}}');
});

test("what JSON cannot hold is refused", async () => {
  const bad: unknown[] = [
    Number.NaN,
    Infinity,
    undefined,
    1n,
    () => 1,
    new Date(0),
    new Map(),
    { a: undefined },
    [undefined],
    new Array(1),
    Symbol("x"),
  ];
  for (const v of bad) await refused(typeof v === "number" ? "non_finite_number" : "unsupported_type", () => canonical(v as Json));
});
