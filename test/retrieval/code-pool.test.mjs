import test from "node:test";
import assert from "node:assert/strict";
import { evaluationPath } from "../../src/intake/kit.mjs";
import { sha256 } from "../../src/lib/canonical.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { codePool } from "../../src/retrieval/code-pool.mjs";
import { createRetriever } from "../../src/retrieval/retriever.mjs";

const REV = "a".repeat(40), NONE = exclusionList({ version: "none" });
const FILE = "// Größe: umlauts move bytes.\nimport x from \"x\";\n\n/** Multiplies safely. */\nexport function mulDiv(a, b) {\n  function inner() { return a; }\n  return inner() * b;\n}\n\nexport const LIMIT = 5;\n";
function indexOf(files, names = {}) {
  const symbols = Object.entries(names).flatMap(([path, list]) => list.map(([name, text]) => { const b = Buffer.from(files[path]), start = b.indexOf(text); return { path, name, kind: "function", exported: true, span: { start, end: start + Buffer.byteLength(text) } }; }));
  return { schema: "dsi.code-index.v1", repo: "example/synthetic", commit: REV, files: Object.fromEntries(Object.entries(files).map(([p, t]) => [p, { blob: sha256(t).slice(0, 40), bytes: Buffer.byteLength(t) }])), symbols };
}
const read = (files) => (paths) => new Map(paths.map((p) => [p, Buffer.from(files[p])]));
const make = (files, names, o = {}) => codePool({ index: indexOf(files, names), read: read(files), ...o });
const FN = FILE.slice(FILE.indexOf("function mulDiv"), FILE.indexOf("}\n\nexport") + 1);

test("passages follow outer definitions, and each citation matches the bytes and lines", () => {
  const files = { "src/a.mjs": FILE }, p = make(files, { "src/a.mjs": [["mulDiv", FN], ["inner", "function inner() { return a; }"], ["LIMIT", "LIMIT = 5"]] }), c = p.chunks(); assert.equal(c.length, 2); assert.match(c[0].title, /mulDiv inner$/);
  for (const x of c) { const b = Buffer.from(FILE).subarray(x.citation.start_byte, x.citation.end_byte); assert.equal(b.toString(), x.text); assert.equal(sha256(b), x.citation.span_sha256); assert.equal(FILE.split("\n").slice(x.citation.start_line - 1, x.citation.end_line).join("\n") + "\n", x.text); }
  assert.equal(c.map((x) => x.text).join(""), FILE);
});
test("a long file is split at lines and nothing is lost", () => {
  const text = Array.from({ length: 500 }, (_, i) => `line ${i} é`).join("\n"), c = make({ "a.md": text }, {}, { max_bytes: 300 }).chunks(); assert.ok(c.length > 10 && c.every((x) => Buffer.byteLength(x.text) <= 300)); assert.equal(c.map((x) => x.text).join(""), text);
});
test("binary files and secret-like passages are left out with a reason", () => {
  const p = make({ "a.bin": "a\0b", "k.mjs": `const k = "${"AKIA"}${"B".repeat(16)}";\n` }); assert.equal(p.chunks().length, 0); assert.deepEqual(p.skipped.map((s) => s.reason), ["not_text", "secret_like_value"]);
});
test("bytes that do not belong to the index are refused", () => {
  const index = indexOf({ "a.mjs": "one\n" }); assert.throws(() => codePool({ index, read: () => new Map([["a.mjs", Buffer.from("other\n")]]) }), { code: "code_blob_changed" }); assert.throws(() => codePool({ index, read: () => new Map() }), { code: "code_blob_missing" }); assert.throws(() => codePool({ index: { schema: "x" }, read }), { code: "code_index_malformed" });
});
test("the retriever finds an indexed function, resolves it and leaves out evaluation files", async () => {
  const files = { "src/a.mjs": FILE, "x/heldout/a.mjs": FILE }, r = createRetriever({ code: make(files, { "src/a.mjs": [["mulDiv", FN]] }), exclusion: NONE }), x = await r.search({ query: "mulDiv", revision: REV, as_of: "2026-01-01T00:00:00Z" }); assert.equal(x.status, "ok"); assert.ok(x.passages.every((p) => p.source.path === "src/a.mjs")); assert.equal(r.resolve(x.passages[0].source).ok, true); assert.ok(x.excluded.some((e) => e.reason === "evaluation_material"));
});
test("both evaluation directories of this repository are evaluation material", () => {
  for (const p of ["evaluation/protocol/x.json", "test/evaluation/a.test.mjs", "evaluation/protocol/eval-answers/a.json", "Evaluation/protocol/x.md", "Test/Evaluation/case.md", "Tools/Intel/bench/a.json", "pkg/evaluation/a.md", "holdouts/a.md", "a/evals/b.md", "evaluations/a.md", "a/held_out/b.md", "docs/evaluation/blind/a.md"]) assert.equal(evaluationPath(p), true, p);
  for (const p of ["src/evaluation.mjs", "docs/evaluation/readme.md", "src/validation/a.mjs"]) assert.equal(evaluationPath(p), false, p);
});
