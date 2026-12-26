// What this package must never become: a second place for formulas, permissions, scheduling or model calls, or a source of JavaScript.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { ROOT } from "./support.ts";

const HERE = new URL("../", import.meta.url);
const code = (text: string) => text.replace(/\/\*[\s\S]*?\*\/|(?<=^|\s)\/\/.*$/gm, "");
const sources = readdirSync(new URL("src/", HERE)).map((name) => [name, readFileSync(new URL(`src/${name}`, HERE), "utf8")] as const);

test("no JavaScript, no compiled file and no package folder is tracked", () => {
  const tracked = execFileSync("git", ["ls-files", "--cached", "--others", "--exclude-standard", "native"], {
    cwd: ROOT,
    encoding: "utf8",
  }).split("\n");
  assert.deepEqual(
    tracked.filter((f) => /\.(?:[cm]?js|jsx|d\.ts|map)$|(?:^|\/)node_modules(?:\/|$)/i.test(f)),
    [],
  );
});

test("only the process transport touches Node, and nothing opens a network connection", () => {
  assert.ok(sources.length >= 12);
  for (const [name, text] of sources) {
    const modules = [...text.matchAll(/from "([^"]+)"/g)].map((m) => m[1] ?? "");
    const outside = modules.filter((m) => !m.startsWith("./") && !m.startsWith("../../../contracts/schemas/"));
    assert.deepEqual(outside, name === "process.ts" ? ["node:child_process", "node:stream", "node:string_decoder"] : [], name);
    assert.doesNotMatch(
      code(text),
      /(?<!async )\bfetch\s*\((?!request: Request\))|WebSocket|XMLHttpRequest|\bimport\(|\beval\(|new Function|globalThis\.process|process\.env/,
      name,
    );
  }
  assert.doesNotMatch(sources.find(([n]) => n === "index.ts")?.[1] ?? "", /process\.ts/, "a Worker must be able to load the index");
});

test("no source knows a formula, a permission rule, a schedule or a model", () => {
  for (const [name, text] of sources) {
    assert.doesNotMatch(code(text), /health_?factor|liquidat|collateral|\bltv\b|borrow|\bapy\b|grade|probabilit/i, name);
    assert.doesNotMatch(code(text), /signature|verifySign|createHmac|grantFor|setInterval|prompt|temperature|embedding/i, name);
  }
});
