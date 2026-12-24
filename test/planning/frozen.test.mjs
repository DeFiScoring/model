// The cases were written from the specification by an author who had not seen the implementation. Do not edit them to get a pass.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { sha256 } from "../../src/lib/canonical.mjs";
import { normalize, sourceProblem } from "../../src/planning/records.mjs";
import { reconcile } from "../../src/planning/reconcile.mjs";

// The repository check refuses anything that looks like a token, so the file has a placeholder. The digest is of the author's bytes.
const FAKE = `ghp_${"A".repeat(36)}`;
const bytes = Buffer.from(readFileSync(new URL("./fixtures/frozen.v1.json", import.meta.url), "utf8").replaceAll("{{FAKE_TOKEN}}", FAKE));
const FROZEN = "963498e330d6290ac88fec65abbb588730c8a7cfdc25d7d7161ad79198f9378b";
const { cases } = JSON.parse(bytes);
const of = (f, type) => f.subjects.filter((s) => s.type === type).map((s) => s.number).sort((a, b) => a - b).join();
const match = (want) => (f) => f.kind === want.kind && (!want.status || f.status === want.status) && of(f, "issue") === (want.issues ?? []).join() && of(f, "pull") === (want.pulls ?? []).join();

test("the frozen cases are the reviewed bytes", () => assert.equal(sha256(bytes), FROZEN));
for (const c of cases) test(`frozen: ${c.id}`, () => {
  const { snapshot } = normalize(c.input), { report } = reconcile(snapshot, null, c.at ? { at: c.at } : {});
  const wrong = [...c.expect.present.filter((w) => !report.findings.some(match(w))).map((w) => ({ missing: w })), ...c.expect.absent.filter((w) => report.findings.some(match(w))).map((w) => ({ unexpected: w }))];
  assert.deepEqual(wrong, []);
  for (const [n, deps] of Object.entries(c.expect.depends_on ?? {})) assert.deepEqual(snapshot.issues.find((x) => x.number === Number(n)).parsed.depends_on.map((d) => d.number).sort((a, b) => a - b), deps);
  for (const g of c.expect.gaps ?? []) assert.ok(snapshot.gaps.includes(g), g);
  for (const f of report.findings) for (const r of f.evidence) assert.equal(sourceProblem(r, { snapshot }), null);
  assert.ok(!JSON.stringify([snapshot, report]).includes(FAKE), "a token was not removed");
});
