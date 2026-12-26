// The faster planner must give the results of the first one. Digests come from revision 194aad0, before the change.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { digest } from "../../src/lib/canonical.mjs";
import { normalize } from "../../src/planning/records.mjs";
import { reconcile } from "../../src/planning/reconcile.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { backlogItems, schedule } from "../../src/planning/schedule.mjs";
import { overlappingPairs, scopeIndex } from "../../src/planning/scopes.mjs";
import { similarPairs } from "../../src/planning/similar.mjs";
import { generate, random } from "../../src/planning/synthetic.mjs";
import { covers } from "../../src/planning/text.mjs";
import { REPO, repository } from "./support.mjs";

const golden = JSON.parse(readFileSync(new URL("./fixtures/before-index.v1.json", import.meta.url), "utf8"));

/** Hub directories, nested scopes, items without a scope, short histories. */
function results(t, seed) {
  const g = generate({ seed, issues: 150 + seed * 30, pulls: 120, split: seed % 2 ? "test" : "development" }), b = repository(t, g.files, g.commits), out = {}, r = random(seed * 77), input = g.input(b.shas);
  const facts = readRepository({ clone: b.dir, name: REPO, rev: b.head, history_limit: seed % 3 ? 5000 : 40 });
  for (const x of input.issues.items) if (r.chance(0.2)) x.body += `\n\nOwned paths · \`src/${r.pick(["invoice", "ledger", "webhook"])}${r.pick(["/", "", "/parser.mjs"])}\``;
  const { snapshot } = normalize(input), items = backlogItems(snapshot);
  // These two were added later: the time of reading, and findings about names that do not exist. Everything else must be the same.
  const { report } = reconcile(snapshot, facts), { read_at, ...inputs } = report.inputs, { missing_named_part, ...counts } = report.counts; // eslint-disable-line no-unused-vars
  assert.equal(read_at, snapshot.observed_at);
  out.report = digest({ ...report, inputs, counts, findings: report.findings.filter((f) => f.kind !== "missing_named_part") });
  for (const method of ["lexical", "structural"]) for (const min of [0, 0.3, 0.6]) out[`${method} ${min}`] = digest(similarPairs(snapshot.issues, { method, min }));
  const list = Array.from({ length: 200 }, (_, id) => ({ id, title: `t${id}`, deps: [...new Set(id ? [r.int(id), r.int(id)].slice(0, r.int(3)) : [])], write: r.chance(0.1) ? null : r.chance(0.1) ? [] : [r.pick(["a", "a/", "a/b", "a/b/c", "b", "b/x/", "c//", "c/"]) + (r.chance(0.5) ? "" : r.int(40))], hours: r.chance(0.2) ? null : [r.int(2), 2 + r.int(3) * r.int(2), 9].sort((a, z) => a - z), risk: "low", dependencies_unknown: r.chance(0.03) }));
  for (const max_writers of [1, 4, 99]) out[`plan ${max_writers}`] = digest([schedule(items.items, { external: items.external, max_writers }).digest, schedule(list, { max_writers }).digest]);
  return out;
}
for (const seed of Object.keys(golden.seeds)) test(`seed ${seed}: findings, pairs and plans equal those of the first planner`, (t) => assert.deepEqual(results(t, Number(seed)), golden.seeds[seed]));

test("the path index never misses a pair that a full comparison finds", () => {
  const r = random(5), name = () => Array.from({ length: 1 + r.int(4) }, () => r.pick(["a", "b", "ab"])).join("/") + r.pick(["", "/", ".js"]);
  const lists = Array.from({ length: 150 }, () => Array.from({ length: r.int(4) }, name)), hit = (x, y) => x.some((p) => y.some((q) => covers(p, q) || covers(q, p)));
  const want = []; for (let i = 0; i < lists.length; i++) for (let j = i + 1; j < lists.length; j++) if (hit(lists[i], lists[j])) want.push([i, j]);
  const got = [...overlappingPairs(lists)];
  assert.ok(want.length > 100 && got.length < (150 * 149) / 2);
  assert.deepEqual(got.filter(([i, j]) => hit(lists[i], lists[j])), want);
  assert.deepEqual([...scopeIndex([[0, "src/a/x.js"], [1, "src/ab"]]).inside("src/a/")], [0]);
});
test("a hub that everyone names does not hide a pair", () => {
  const lists = [["src/"], ["src/a"], ["src/b"], ["docs/"]];
  assert.deepEqual([...overlappingPairs(lists)], [[0, 1], [0, 2]]);
});
