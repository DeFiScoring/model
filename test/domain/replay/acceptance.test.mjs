// The acceptance page names tests. A renamed or deleted test must not stay there as evidence.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../../", import.meta.url)), read = (f) => readFileSync(root + f, "utf8");
test("every test that the acceptance page quotes exists", () => {
  const names = new Set(["test/domain", "test/evaluation"].flatMap((d) => readdirSync(root + d, { recursive: true }).filter((f) => f.endsWith(".test.mjs")).flatMap((f) => [...read(`${d}/${f}`).matchAll(/\btest\("((?:[^"\\]|\\.)*)"/g)].map((m) => m[1]))));
  const rows = read("src/domain/replay/ACCEPTANCE.md").split("\n").filter((l) => l.startsWith("| ")).map((l) => l.split(" | ").slice(1).join(" | ")), quoted = rows.flatMap((l) => [...l.matchAll(/"([^"]+)"/g)].map((m) => m[1]));
  assert.ok(quoted.length > 60, `${quoted.length} quoted`); assert.deepEqual(quoted.filter((q) => !names.has(q)), []);
});
test("every golden case that the page counts on exists with that meaning", () => {
  const title = Object.fromEntries(JSON.parse(read("test/domain/lending/golden.v1.json")).cases.map((c) => [c.case_id.slice(-3), c.title]));
  for (const [id, words] of [["001", /collateral 100, threshold 80%, debt 80/], ["002", /One-cent adverse/], ["003", /Zero debt/], ["005", /6, 8 and 18 decimals/], ["008", /Rounding tie/], ["010", /Missing collateral price/], ["014", /never masks/], ["015", /minus one/], ["016", /plus one/]]) assert.match(title[id], words);
});
