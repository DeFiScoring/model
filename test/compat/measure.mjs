// Time to build the website lock: node test/compat/measure.mjs [FILES] [RUNS]
import assert from "node:assert/strict";
import { buildLock } from "../../src/compat/lock.mjs";
import { syntheticRepo } from "../support/repo.mjs";
import { print, timed, withFixtures } from "../support/measure.mjs";

const lib = (i) => `tools/lib/m${i}.mjs`;
const sample = (files) => withFixtures(async (t) => {
  const r = syntheticRepo(t);
  const count = files / 2;
  const list = Array.from({ length: count }, (_, i) => i + 1);
  const baseline = r.commit(Object.fromEntries(list.flatMap((i) => [[lib(i), `export const v${i} = ${i};\n// ${"x".repeat(4000)}\n`], [`test/m${i}.mjs`, `// ${i}\n`]])));
  const map = {
    schema: "dsi.compat-map.v1", product: { repo: "example/product", baseline }, pull_requests: [], licence: { disposition: "unreviewed", note: "synthetic" }, related: [],
    capabilities: list.map((i) => ({ id: `INT-${String(i).padStart(3, "0")}`, website_issue: i, title: `Capability ${i}`, title_source: "synthetic", artifacts: [lib(i), `test/m${i}.mjs`], consumers: [2], known_gaps: [] })),
  };
  const { ms, value } = await timed(() => buildLock(r.dir, map, { count }));
  assert.equal(Object.keys(value.artifacts).length, files);
  return { lock: ms };
});
await print({ name: "compatibility lock", unit: "files", size: 400, runs: 10, sample });
