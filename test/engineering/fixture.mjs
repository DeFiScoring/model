// A synthetic repository whose second commit breaks narrative provenance, next to unrelated changes.
import path from "node:path";
import { syntheticRepo, tempDir } from "../support/repo.mjs";
import { TaskStore } from "../../src/orchestration/store.mjs";
import { at, lead, security, verifier, writer } from "../orchestration/kit.mjs";

const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';
export const GOOD = {
  "src/provenance.mjs": `// Describes where a narrative came from.
export function describeSource(run) {
  const revision = run.revision ?? "unknown";
  return {
    model: run.model,
    revision,
    generated: run.generated === true,
  };
}
`,
  "src/narrative.mjs": `import { describeSource } from "./provenance.mjs";
import { sentence } from "./format.mjs";

export function buildNarrative(run, text) {
  return { text: sentence(text), provenance: describeSource(run) };
}
`,
  "src/format.mjs": `export function sentence(text) {
  const t = text.trim();
  return t.endsWith(".") ? t : t + ".";
}

export function title(text) {
  return text.toUpperCase();
}
`,
  "src/other.mjs": "export const half = (n) => n / 3;\n",
  "test/format.test.mjs": `${T}import { sentence, title } from "../src/format.mjs";
test("ends with a stop", () => assert.equal(sentence(" a "), "a."));
test("title", () => assert.equal(title("a"), "A"));
`,
  "test/other.test.mjs": `${T}import { half } from "../src/other.mjs";
test("half", () => assert.equal(half(4), 2));
`,
  "package.json": '{ "name": "synthetic", "type": "module", "private": true }\n',
  ".github/workflows/ci.yml": "name: CI\non: push\njobs: {}\n",
};
export const REGRESSION = `${T}import { buildNarrative } from "../src/narrative.mjs";
test("a narrative names the model that wrote it", () => {
  const { provenance } = buildNarrative({ model: "synthetic-model", provider: "synthetic-provider", revision: "r1", generated: true }, "Text");
  assert.deepEqual(provenance, { model: "synthetic-model", revision: "r1", generated: true });
});
`;
export const BROKEN = {
  "src/provenance.mjs": GOOD["src/provenance.mjs"].replace("model: run.model", "model: run.provider"),
  "src/format.mjs": GOOD["src/format.mjs"].replace("export function title", "/** Upper case for headings. */\nexport function title"),
};

export function seeded(t, broken = BROKEN, extra = {}, options = {}) {
  const r = syntheticRepo(t);
  const good = r.commit({ ...GOOD, ...extra }, "good");
  const base = r.commit(broken, "break provenance");
  const store = new TaskStore(path.join(tempDir(t), "t.sqlite"), { anchor: path.join(tempDir(t), "anchor.json"), ...options });
  t.after(() => store.close());
  let n = 0;
  return {
    r, store, args: {
      repo: r.dir, name: "example/narrative", base, good, testFile: "test/narrative.test.mjs", regression: REGRESSION,
      scope: { read: ["src/", "test/"], write: ["src/", "test/"], exclude: [] },
      budget: { max_steps: 5, max_wall_ms: 600000, max_tokens: 0, max_files: 3, max_changed_lines: 20 },
      store, actors: { lead, writer, verifier, security }, clock: () => at(n++),
    },
  };
}
export const ci = (sha, over = {}) => ({ sha, result: "failed", checks: [{ id: "check", state: "failed" }], mixed_outcomes: [], ...over });
