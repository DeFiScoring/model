import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, resolve, sep } from "node:path";

const domain = fileURLToPath(new URL("../../../src/domain/", import.meta.url)), shared = resolve(domain, "../lib");
const areas = ["assurance", "chains", "lending", "replay", "risk"];
const files = areas.flatMap((a) => readdirSync(join(domain, a), { recursive: true }).filter((f) => f.endsWith(".mjs")).map((f) => join(domain, a, f)));

test("domain modules import only each other and the shared digest: no files, network, processes, clock or unseeded randomness", () => {
  assert.ok(files.length > 15);
  for (const f of files) {
    const text = readFileSync(f, "utf8"), code = text.replace(/^\s*\/\/.*$/gm, "").replace(/\/\*[\s\S]*?\*\//g, "");
    for (const [, spec] of code.matchAll(/\b(?:from\s+|import\s*\(?\s*)["']([^"']+)["']/g)) { assert.ok(spec.startsWith("."), `${f}: ${spec}`); const to = resolve(dirname(f), spec); assert.ok(to.startsWith(domain) || to === shared + sep + "canonical.mjs", `${f}: ${spec}`); }
    assert.doesNotMatch(code, /Math\.random|Date\.now|new Date\(\)|\bfetch\(|process\.|globalThis|\beval\(|import\s*\(/, f);
  }
});
