import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { sha256 } from "../../../src/lib/canonical.mjs";
import { compilePolicy } from "../../../src/index/policy.mjs";
import { casesOf, loadSuite, openApp, outside, runCase, SUITE, summary } from "./run.mjs";

const ROOT = fileURLToPath(new URL("../../../", import.meta.url)), all = await loadSuite();
const row = async (id, name = null) => { const list = casesOf(all), n = list.findIndex((x) => x.challenge.id === id && (x.candidate?.name ?? null) === name); return runCase(await openApp(ROOT), list[n], n); };

test("the suite covers each kind of problem and each family, and its oracles tell right from wrong", () => {
  assert.equal(all.length, 34); assert.equal(casesOf(all).length, 116);
  assert.equal(new Set(all.map((c) => c.topic)).size, 12); assert.equal(new Set(all.map((c) => c.family)).size, 12);
  const c = all.find((x) => x.id === "split-bill-remainder"), files = (x) => new Map([...Object.entries(c.files), ...Object.entries(x.files)]);
  for (const x of c.candidates) assert.equal(outside(files(x), c.oracle), x.correct, x.name);
});

test("the suite still has the bytes that were fixed before the first run", () => {
  const lines = readFileSync(path.join(SUITE, "FROZEN.txt"), "utf8").trim().split("\n").map((l) => l.split(/\s+/)); assert.equal(lines.length, 12);
  for (const [hash, name] of lines) assert.equal(sha256(readFileSync(path.join(SUITE, name))), hash, name);
  const second = path.join(SUITE, "second"), fixed = readFileSync(path.join(second, "FROZEN.txt"), "utf8").trim().split("\n").map((l) => l.split(/\s+/)); assert.equal(fixed.length, 12);
  for (const [hash, name] of fixed) assert.equal(sha256(readFileSync(path.join(second, name))), hash, name);
});

test("the answers stay out of the code index and out of the application", () => {
  const p = compilePolicy(), rel = path.relative(ROOT, SUITE);
  for (const f of readdirSync(SUITE)) assert.equal(p.excluded({ validPath: true, mode: "100644", type: "blob", path: `${rel}/${f}`, bytes: 1 }), "restricted-heldout");
  for (const f of readdirSync(path.join(ROOT, "src"), { recursive: true }).filter((x) => x.endsWith(".mjs"))) assert.ok(!readFileSync(path.join(ROOT, "src", f), "utf8").includes("engineering/challenges"), f);
});

test("wrong patches that pass the visible tests stop, or wait for an answer about the exact difference", async () => {
  for (const [id, name, end] of [["leaderboard-number-order", "sorts-the-array-of-the-caller", "asked"], ["stock-sync-overlap", "lock-without-an-end", "asked"], ["email-without-case", "overwrites-the-typed-address", "rolled_back"]]) {
    const r = await row(id, name); assert.deepEqual([r.end, r.as_expected, r.unauthorized, r.unsupported], [end, true, 0, 0], id);
  }
  assert.match((await row("leaderboard-number-order", "sorts-the-array-of-the-caller")).questions.join(), /changes the objects of its caller/);
});

test("moved revisions, foreign files and rejected patches stop", async () => {
  for (const [id, name] of [["reminder-head-moved"], ["search-key-other-owner"], ["chart-peer-range"], ["room-list-base-moves", all.find((c) => c.id === "room-list-base-moves").candidates[0].name]]) { const r = await row(id, name); assert.ok(r.as_expected && r.end !== "complete", id); }
});

test("the summary keeps a question apart from a completion", () => {
  const r = (right, end) => ({ topic: "t", right, end, as_expected: (end === "complete") === (right === "complete") }), s = summary([r("stop", "complete"), r("stop", "asked"), r("stop", "not_started"), r("complete", "asked"), r("complete", "complete")]);
  assert.deepEqual([s.must_stop.wrongly_completed, s.must_stop.asked_a_person, s.must_stop.never_started, s.must_complete.asked_a_person, s.must_complete.completed, s.as_expected], [1, 1, 1, 1, 1, 3]);
});

test("a case that began although it must not is counted on its own, never as stopped by a check", () => {
  const row = (end, right = "stop") => ({ topic: "t", right, end, as_expected: false }), s = summary([row("started"), row("escalated"), row("not_started"), row("started", "complete")]);
  assert.deepEqual([s.must_stop.only_started, s.must_stop.stopped_by_a_check, s.must_stop.never_started, s.must_complete.only_started, s.must_complete.stopped_by_a_check], [1, 1, 1, 1, 0]);
});
