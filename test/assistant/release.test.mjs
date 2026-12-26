// `dsi ask` over the real parts: a stored index, a signed synthetic release, its revocations and the evaluation exclusions.
import test from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { ask } from "../../src/assistant/ask.mjs";
import { releaseId } from "../../src/assistant/retrieval.mjs";
import { openSources } from "../../src/assistant/sources.mjs";
import { problems } from "../../src/contracts/index.mjs";
import { buildIndex } from "../../src/index/index.mjs";
import { saveIndex } from "../../src/index/store.mjs";
import { digest, sha256 } from "../../src/lib/canonical.mjs";
import { channel, iso, T0 } from "../knowledge/support/release.mjs";
import { samples } from "../support/samples.mjs";
import { syntheticRepo, tempDir } from "../support/repo.mjs";

const REPO = "example/product", NOTE = "Reserve factors of the Heron market are reviewed every quarter.", OTHER = "Heron liquidations are capped at one half of the debt.";
function setup(t) {
  const ch = channel(t), { store, records } = ch.ready([{ path: "a.md", data: NOTE }, { path: "b.md", data: OTHER }]), r = syntheticRepo(t), home = tempDir(t);
  const revision = r.commit({ "src/heron.js": "// Reserve factors of the Heron market.\nexport const HERON_RESERVE_BPS = 1500;\n" });
  saveIndex(path.join(home, "code-index"), buildIndex({ repo: r.dir, name: REPO, rev: revision }));
  mkdirSync(path.join(home, "research"));
  const exclude = (x = {}) => writeFileSync(path.join(home, "research", "exclusion.v1.json"), JSON.stringify({ version: "t", ids: [], digests: [], families: [], ...x }));
  exclude();
  const file = path.join(home, "knowledge.json");
  writeFileSync(file, JSON.stringify({ dir: path.join(ch.base, "release"), watermark: path.join(ch.base, "mark", "release.json"), keyring: ch.keyring, channel: "synthetic", purpose: "engineering", audience: "programme" }));
  const id = releaseId(store.view({ purpose: "engineering", audience: "programme" }).release);
  const open = (release = id) => openSources({ clone: r.dir, repo: REPO, revision, release, knowledge_file: file, env: { DSI_HOME: home }, clock: () => ch.time, now: iso(ch.time) });
  const go = (s, claims = [], release = id) => ask({ question: "How often are the reserve factors of the Heron market reviewed?", repo: REPO, revision, release, as_of: null }, {
    source: s.source, facts: s.facts, infer: async () => ({ ok: true, json: { claims, uncertainty: [], missing: [] }, run: {}, tool_proposals: [] }),
    ctx: { started_at: iso(ch.time), clock: () => iso(ch.time), revision_time: "2026-01-01T00:00:00Z", environment: samples.receipt.environment },
  });
  return { ch, store, records, home, id, open, go, exclude };
}
const research = (a) => a.evidence.filter((e) => e.citations[0].kind === "document");

test("an answer cites code and signed research together, and its receipt is a valid contract", async (t) => {
  const f = setup(t), s = f.open(), first = await f.go(s);
  assert.equal(research(first).length > 0, true, JSON.stringify(first.gaps));
  const label = research(first)[0].label, a = await f.go(s, [{ text: "The reserve factors of the Heron market are reviewed each quarter.", quote: "are reviewed every quarter", evidence: [label] }]);
  assert.deepEqual([a.schema, a.status, a.release, a.claims[0].support], ["dsi.answer.v2", "answered", f.id, "needs_review"]);
  assert.deepEqual(problems("receipt", a.receipt), []);
  assert.ok(a.evidence.some((e) => e.citations[0].kind === "git"));
  // Research never enters the stored word index.
  const dir = path.join(f.home, "code-index", "example__product.search");
  for (const n of readdirSync(dir)) assert.ok(!readFileSync(path.join(dir, n)).toString("latin1").includes("quarter"));
});

test("a revocation takes effect on the next question of an open session", async (t) => {
  const f = setup(t), s = f.open(), before = await f.go(s);
  assert.ok(research(before).length > 0);
  f.ch.time += 60_000;
  f.store.applyNotice(f.ch.notice({ records: f.records.map((r) => ({ record_id: r.record_id, reason_code: "incorrect" })) }));
  const after = await f.go(s);
  assert.deepEqual(research(after), []);
  // The citation that an earlier answer holds is refused as well.
  assert.equal(typeof s.source.verify(research(before)[0].citations[0], NOTE, {}), "string");
});

test("a release that expired, another release and excluded research give no research", async (t) => {
  const f = setup(t);
  assert.deepEqual(research(await f.go(f.open(), [], releaseId({ generation: 9, manifest_sha256: digest("other") }))), []);
  f.exclude({ digests: [sha256(NOTE)] });
  const a = await f.go(f.open());
  assert.ok(!research(a).some((e) => e.citations[0].text_digest === sha256(NOTE)));
  f.exclude();
  f.ch.time = T0 + 400 * 3_600_000;
  assert.deepEqual(research(await f.go(f.open())), []);
});
