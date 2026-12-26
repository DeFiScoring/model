import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { main } from "../../../src/cli/dsi.mjs";
import { requestOf } from "../../../src/engineering/app/evaluation/fixtures.mjs";
import { setup } from "./kit.mjs";

const git = (dir, args, input) => execFileSync("git", ["-C", dir, ...args], { input, encoding: "utf8" });
async function dsi(...argv) { let out = "", err = ""; const exit = await main(["engineer", ...argv], { out: (s) => { out += s; }, err: (s) => { err += s; } }); return { exit, err, json: out ? JSON.parse(out) : null }; }

test("families, templates and checks", async (t) => {
  assert.equal(Object.keys((await dsi("families")).json).length, 12);
  assert.deepEqual((await dsi("template", "kv_cache")).json.request.inputs, { max_age_seconds: 0 });
  assert.equal((await dsi("template", "rocket")).exit, 5); assert.equal((await dsi("template")).exit, 2); assert.equal((await dsi("nope")).exit, 2);
  const s = setup(t, "kv_cache"), file = path.join(s.dir, "request.json");
  writeFileSync(file, JSON.stringify(s.input.request)); assert.equal((await dsi("check", "--request", file)).exit, 0);
  writeFileSync(file, JSON.stringify({ ...s.input.request, write: ["docs/"] }));
  const bad = await dsi("check", "--request", file); assert.equal(bad.exit, 1); assert.deepEqual(bad.json.problems, ["outside_family_scope:docs/", "target_outside_write_scope:src/settings.mjs"]);
  assert.match((await dsi("check", "--request", path.join(s.dir, "none.json"))).err, /unreadable_json/);
});

test("prepare reuses the stored index and updates it for a later commit", async (t) => {
  const s = setup(t, "kv_cache"), before = process.env.DSI_HOME; process.env.DSI_HOME = path.join(s.dir, "home"); t.after(() => { if (before === undefined) delete process.env.DSI_HOME; else process.env.DSI_HOME = before; });
  const write = (name, x) => { const f = path.join(s.dir, `${name}.json`); writeFileSync(f, JSON.stringify(x)); return f; };
  const args = (head, more = []) => ["prepare", "--request", write("request", requestOf("kv_cache", head)), "--backlog", write("backlog", s.input.backlog), "--ownership", write("ownership", s.input.ownership), "--repo", s.clone, "--name", s.input.name, "--head", head, ...more];
  const one = await dsi(...args(s.head)); assert.equal(one.exit, 0, one.err); assert.equal(one.json.index, "built");
  const two = await dsi(...args(s.head)); assert.deepEqual([two.json.index, two.json.digest], ["stored", one.json.digest]);
  git(s.clone, ["fast-import", "--quiet"], `commit refs/heads/main\ncommitter Synthetic <synthetic@example.invalid> 1767600000 +0000\ndata 4\nMore\nfrom ${s.head}\nM 100644 inline src/more.mjs\ndata 23\nexport const more = 1;\n\n`);
  const stop = async (sources) => { const r = await dsi(...args(s.head, ["--sources", write("sources", sources)])); assert.equal(r.json, null); return [r.exit !== 0, /sources_not_valid|source_not_found/.exec(r.err)?.[0]]; };
  assert.deepEqual(await stop({ schema: "other" }), [true, "sources_not_valid"]);
  assert.deepEqual(await stop({ schema: "dsi.engineering-sources.v1", exclusions: write("none", { version: "none", ids: [], digests: [], families: [] }), memory: null, release: { dir: path.join(s.dir, "typo"), watermark: path.join(s.dir, "w"), keyring: write("keys", {}), channel: "synthetic", purpose: "engineering", audience: "programme" } }), [true, "source_not_found"]);
  assert.equal(one.json.dossier.evidence.reason, "sources_not_supplied");
  const head = git(s.clone, ["rev-parse", "refs/heads/main"]).trim(), three = await dsi(...args(head, ["--from", s.head]));
  assert.deepEqual([three.exit, three.json.index], [0, "updated"]);
  const old = await dsi(...args(s.head, []).map((a, i, all) => (all[i - 1] === "--head" ? head : a)));
  assert.equal(old.exit, 5); assert.deepEqual(old.json.dossier.reasons.map((r) => r.reason), ["base_moved"]);
});

test("a part of the evaluation can run alone", async () => {
  const r = await dsi("evaluate", "--only", "documentation-", "--authority", "test");
  assert.deepEqual([r.exit, r.json.workflows, r.json.as_expected, r.json.authority, r.json.qualified], [0, 3, 3, "test-authority", false]);
  for (const bad of [["--part", "3/2"], ["--part", "0/1"], ["--authority", "real"], ["--only", "nothing-like-this"]]) assert.equal((await dsi("evaluate", ...bad)).exit, 2);
});
