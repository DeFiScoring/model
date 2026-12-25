// Time of a full build against an update after one changed file: node test/index/measure.mjs [FILES] [RUNS]
import assert from "node:assert/strict";
import { buildIndex, updateIndex } from "../../src/index/index.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { syntheticRepo } from "../support/repo.mjs";
import { print, timed, withFixtures } from "../support/measure.mjs";

const NAME = "example/app";
const file = (i, extra = "") => `import { f${i - 1} } from "./m${i - 1}.js";\nexport function f${i}(a) {\n  const b = a.map((x) => x + ${i});\n  return f${i - 1}(b);\n}\nexport const g${i} = (db) => db.prepare("SELECT id FROM t${i % 10}").all();\n${extra}`;
const sample = (files) => withFixtures(async (t) => {
  const r = syntheticRepo(t);
  const tree = { "src/m0.js": "export const f0 = (x) => x;\n" };
  for (let i = 1; i < files; i++) tree[`src/m${i}.js`] = file(i);
  const first = r.commit(tree);
  const second = r.commit({ [`src/m${files - 1}.js`]: file(files - 1, "export const added = 1;\n") });
  const full = await timed(() => buildIndex({ repo: r.dir, name: NAME, rev: first }));
  const update = await timed(() => updateIndex(full.value, { repo: r.dir, rev: second }));
  const again = buildIndex({ repo: r.dir, name: NAME, rev: second });
  assert.equal(digest(update.value.index), digest(again.index));
  return { full: full.ms, update: update.ms };
});
await print({ name: "code index", unit: "files", size: 400, runs: 5, sample });
