import test from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { openSources } from "../../src/assistant/sources.mjs";
import { buildIndex } from "../../src/index/index.mjs";
import { saveIndex } from "../../src/index/store.mjs";
import { syntheticRepo, tempDir } from "../support/repo.mjs";

const NOW = "2026-06-01T00:00:00.000Z", REPO = "example/product";
const WORDS = "cache reserve oracle price stale limit borrow supply market index record health factor ledger event window".split(" ");
/** Files with a fixed seed. Some share their text, so that scores are equal and only the order of the IDs decides. */
function files(n) {
  let s = 7; const r = (k) => (s = (s * 1103515245 + 12345) & 0x7fffffff) % k, w = () => WORDS[r(WORDS.length)], out = {};
  for (let i = 0; i < n; i++) {
    const a = w(), b = w(), name = `${a}${b[0].toUpperCase()}${b.slice(1)}${i % 7}`;
    out[`src/m${i % 5}/f${i}.js`] = `// The ${w()} ${w()} of the ${w()}.\nexport function ${name}(${a}_id) {\n  return ${a}_id + ${r(9)}; // "${w()} ${w()}"\n}\n\nexport const ${b}_LIMIT_${i % 4} = ${r(500)};\n`;
  }
  out["docs/a.md"] = "# Notes\n\nThe cache holds a read error apart from a miss.\nﬁle ligature and the `reserveIndex1` value.\n";
  out["docs/heldout/secret.md"] = "The cache answer key says reserve oracle.\n";
  return out;
}
function setup(t, o = {}) {
  const r = syntheticRepo(t), home = tempDir(t), env = { DSI_HOME: home };
  const commit = r.commit(o.files ?? files(120));
  saveIndex(path.join(home, "code-index"), buildIndex({ repo: r.dir, name: REPO, rev: commit }));
  mkdirSync(path.join(home, "research"), { recursive: true });
  const exclude = (x = {}) => writeFileSync(path.join(home, "research", "exclusion.v1.json"), JSON.stringify({ version: "t", ids: [], digests: [], families: [], ...x }));
  exclude();
  const open = (x = {}) => openSources({ clone: r.dir, repo: REPO, revision: commit, release: "none", env, clock: () => Date.parse(NOW), now: NOW, limit: 8, ...x });
  const find = async (s, question) => s.source.search({ question, revision: commit, release: "none", as_of: null });
  const dir = path.join(home, "code-index", "example__product.search");
  return { r, env, home, commit, exclude, open, find, dir, stored: () => readdirSync(dir) };
}
const QUESTIONS = ["How does the cache treat a read error?", "Where is reserveIndex1 used?", "stale oracle price limit", "`cache_id`", "\"read error\" cache", "borrow_LIMIT_2 health factor", "is_a a_x $b", "`the`", "ﬁle ligature", "nothing about bread here", "market", "supplySupply3 window"];

test("the word index gives the same passages, scores and gaps as the whole pool", async (t) => {
  const f = setup(t), whole = f.open({ use_cache: false }), first = f.open(), later = f.open();
  let found = 0;
  for (const q of QUESTIONS) {
    const want = await f.find(whole, q);
    assert.deepEqual(await f.find(first, q), want, q);
    assert.deepEqual(await f.find(later, q), want, q);
    found += want.items.length;
  }
  assert.ok(found > 20);
  // The second one read the file and did not split the repository.
  assert.deepEqual([first.timing.build_word_index > 0, "build_word_index" in later.timing, "cut_all_passages" in later.timing], [true, false, false]);
});

test("evaluation material is neither found nor stored, and a new exclusion list replaces the index", async (t) => {
  const f = setup(t), q = QUESTIONS[0], before = await f.find(f.open(), q);
  assert.ok(before.items.every((x) => !x.evidence.citations[0].path.includes("heldout")));
  assert.ok(!readFileSync(path.join(f.dir, f.stored()[0])).includes("heldout"));
  const [old] = f.stored(), top = before.items[0].evidence.citations[0];
  f.exclude({ digests: [top.span_sha256] });
  const s = f.open(), after = await f.find(s, q);
  assert.ok(after.items.every((x) => x.evidence.citations[0].span_sha256 !== top.span_sha256));
  assert.ok(s.timing.build_word_index > 0);
  assert.deepEqual([f.stored().length, f.stored()[0] === old], [1, false], "words of excluded material do not stay on disk");
  // The counts change too, exactly as if the passage had never been there.
  assert.deepEqual(after, await f.find(f.open({ use_cache: false }), q));
});

test("a damaged, shortened or foreign file is built again and never changes an answer", async (t) => {
  const f = setup(t), q = QUESTIONS[0], want = await f.find(f.open(), q), file = path.join(f.dir, f.stored()[0]), good = readFileSync(file);
  const flip = Buffer.from(good); flip[flip.length - 9] ^= 1;
  for (const bytes of [flip, good.subarray(0, good.length - 4), Buffer.alloc(0), Buffer.from("x")]) {
    writeFileSync(file, bytes);
    const s = f.open();
    assert.deepEqual(await f.find(s, q), want);
    assert.ok(s.timing.build_word_index > 0);
    assert.ok(readFileSync(file).equals(good), "the new file is the same as the first one");
  }
});

test("another revision has its own index", async (t) => {
  const f = setup(t);
  await f.find(f.open(), QUESTIONS[0]);
  const next = f.r.commit({ "docs/a.md": "# Notes\n\nThe cache treats a read error like a miss now.\n" });
  const o = { revision: next };
  assert.throws(() => f.open(o), { code: "index_missing" });
  saveIndex(path.join(f.home, "code-index"), buildIndex({ repo: f.r.dir, name: REPO, rev: next }));
  const s = f.open(o), r = await s.source.search({ question: QUESTIONS[0], revision: next, release: "none", as_of: null });
  assert.ok(r.items.some((x) => x.text.includes("like a miss now")) && r.items.every((x) => x.evidence.citations[0].commit === next));
  assert.equal(f.stored().length, 2);
});

test("each passage is read from Git again, so the stored index cannot supply text", async (t) => {
  const f = setup(t), s = f.open(), r = await f.find(s, QUESTIONS[0]);
  assert.ok(r.items.length > 0);
  for (const x of r.items) {
    assert.equal(s.source.verify(x.evidence.citations[0], x.text, {}), null);
    assert.equal(typeof s.source.verify(x.evidence.citations[0], `${x.text} `, {}), "string");
  }
  const raw = readFileSync(path.join(f.dir, f.stored()[0])).toString("latin1");
  assert.ok(!raw.includes("holds a read error apart"));
});
