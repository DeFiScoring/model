import test from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { computedSource, answerAs, proposeEdits } from "../../src/assistant/specialists.mjs";
import { createReadOnlyPort, portSubject } from "../../src/assistant/engineering-port.mjs";
import { askRouted, checkBackends, developmentRouter, productionRouter } from "../../src/assistant/routed.mjs";
import { openSources } from "../../src/assistant/sources.mjs";
import { createBackend } from "../../src/assistant/backend.mjs";
import { run } from "../../src/assistant/command.mjs";
import { DEMO_BACKEND } from "../../src/assistant/demo.mjs";
import { isVerifier } from "../../src/engineering/patch.mjs";
import { buildIndex } from "../../src/index/index.mjs";
import { saveIndex } from "../../src/index/store.mjs";
import { createScriptedProvider } from "../../src/inference/providers/scripted.mjs";
import { setSwitch } from "../../src/telemetry/kill-switch.mjs";
import { switchFile } from "../../src/telemetry/command.mjs";
import { sha256 } from "../../src/lib/canonical.mjs";
import { samples } from "../support/samples.mjs";
import { syntheticRepo, tempDir } from "../support/repo.mjs";

const NOW = "2026-06-01T00:00:00.000Z", REPO = "example/product", D = (c) => c.repeat(64);
const CLAIMS = [{ text: "An entry lasts for 300 seconds.", quote: "Entries expire after 300 seconds.", evidence: ["E1"] }, { text: "A null result stands for a miss.", quote: "A miss returns null.", evidence: ["E1"] }];
const said = (json, o = {}) => ({ ok: true, json, run: { model_digest: D("a"), synthetic: true }, tool_proposals: [], tokens_in: 900, tokens_out: 100, ...o });
const answers = (claims = CLAIMS, o) => async () => said({ claims, uncertainty: [], missing: [] }, o);
const verdicts = (...v) => async () => said({ verdicts: v.map((outcome, i) => ({ item: i + 1, outcome, why: "" })) }, { run: { model_digest: D("b"), synthetic: true } });
const entry = (id, use, family, c) => ({ id, use, family, config: { allow_unqualified: true, model_id: `m-${id}`, model_digest: D(c), context_tokens: 16384, memory_bytes: 1e9 } });

function setup(t) {
  const r = syntheticRepo(t), home = tempDir(t);
  const revision = r.commit({ "docs/cache.md": "Entries expire after 300 seconds.\nA miss returns null.\n", "src/cache.js": "export function readCache(key) {\n  return key;\n}\n", "src/use.js": "import { readCache } from \"./cache.js\";\nexport const v = readCache(1);\n" });
  saveIndex(path.join(home, "code-index"), buildIndex({ repo: r.dir, name: REPO, rev: revision }));
  mkdirSync(path.join(home, "research"));
  writeFileSync(path.join(home, "research", "exclusion.v1.json"), '{"version":"t","ids":[],"digests":[],"families":[]}');
  const { source, facts } = openSources({ clone: r.dir, repo: REPO, revision, release: "none", env: { DSI_HOME: home }, clock: () => Date.parse(NOW), now: NOW });
  const ctx = { started_at: NOW, clock: () => NOW, revision_time: "2026-01-01T00:00:00.000Z", environment: samples.receipt.environment };
  const query = (question = "When do entries expire after a miss?") => ({ question, repo: REPO, revision, release: "none", as_of: null });
  /** backends: { id: infer }. calls counts what each one was asked. */
  const go = (backends, { list = [entry("one", "author", "alpha", "a"), entry("two", "challenger", "beta", "b")], question, ...o } = {}) => {
    const calls = {}, router = o.router ?? developmentRouter(checkBackends(list), "code", NOW);
    const backend_of = (id) => { const b = list.find((x) => x.config.model_id === id); return { model_digest: b.config.model_digest, infer: (req) => { calls[b.id] = (calls[b.id] ?? 0) + 1; return backends[b.id](req); } }; };
    return askRouted(query(question), { source, facts, backend_of, budget_bytes: 8e9, at: NOW, ctx, ...o, router }).then((x) => ({ ...x, calls }));
  };
  return { r, home, revision, source, ctx, query, go };
}

test("the index answers its own questions and no model starts", async (t) => {
  const f = setup(t), r = await f.go({}, { question: "Who calls `readCache`?" });
  assert.deepEqual([r.answer.status, r.answer.answered_by, r.qualification, r.route.reason, r.calls], ["answered", "repository_index", "no_model_used", "deterministic_tool", {}]);
  // "Nothing found" is the answer of the index. A model does not fill the gap.
  const none = await f.go({}, { question: "Where is `writeCache` defined?" });
  assert.deepEqual([none.answer.status, none.calls], ["abstained", {}]);
});

test("the production policy has no qualified model, so other questions end as an abstention with passages", async (t) => {
  const f = setup(t), r = await f.go({}, { router: productionRouter() });
  assert.deepEqual([r.answer.status, r.route.outcome, r.route.reason, r.route.used.tokens], ["abstained", "abstained", "no_qualified_route", 0]);
  assert.ok(r.answer.evidence.length > 0);
  assert.throws(() => checkBackends([{ ...entry("x", "author", "a", "a"), config: { ...entry("x", "author", "a", "a").config, allow_unqualified: false } }]), { code: "no_model_is_qualified" });
});

test("a model answer that nobody objected to still needs a person, and says that it is unqualified", async (t) => {
  const f = setup(t), r = await f.go({ one: answers(), two: verdicts("allow", "allow") });
  assert.deepEqual([r.answer.status, r.needs_person, r.qualification, r.synthetic_backend, r.route.reason, r.answer.receipt.result], ["answered", true, "unqualified_development_run", true, "model_needs_person", "incomplete"]);
  assert.ok(r.answer.claims.every((c) => c.support === "needs_review"));
  assert.deepEqual([r.route.steps.map((s) => s.kind), r.route.used.tokens, r.calls], [["tool", "model", "review"], 2000, { one: 1, two: 1 }]);
});

test("an objection removes that claim, and a review that fails withholds the answer", async (t) => {
  const f = setup(t), some = await f.go({ one: answers(), two: verdicts("allow", "deny") });
  assert.deepEqual([some.answer.claims.map((c) => c.text), some.answer.rejected_claims.map((c) => c.reason)], [[CLAIMS[0].text], ["reviewer_objected"]]);
  const all = await f.go({ one: answers(), two: verdicts("deny", "deny") });
  assert.deepEqual([all.answer.status, all.answer.claims.length, all.route.reason], ["abstained", 0, "reviewer_objected"]);
  for (const two of [verdicts("allow"), async () => ({ ok: false, error: { code: "timeout" }, tool_proposals: [] }), verdicts("abstain", "allow")]) {
    const r = await f.go({ one: answers(), two });
    assert.deepEqual([r.answer.status, r.answer.claims.length], ["abstained", 0]);
    assert.ok(!JSON.stringify(r).includes(CLAIMS[1].text), "a withheld claim is not printed");
  }
});

test("without a second family the author is not asked, and a person can choose to go without a review", async (t) => {
  const f = setup(t), list = [entry("one", "author", "alpha", "a"), entry("two", "challenger", "alpha", "b")];
  const r = await f.go({ one: answers() }, { list });
  assert.deepEqual([r.answer.status, r.route.reason, r.calls], ["abstained", "no_independent_reviewer", {}]);
  const alone = await f.go({ one: answers() }, { list: list.slice(0, 1), needs_review: false });
  assert.deepEqual([alone.answer.status, alone.needs_person, alone.answer.receipt.result], ["answered", true, "incomplete"]);
});

test("one budget covers every step, a missing count costs the whole share, and going over withholds the answer", async (t) => {
  const f = setup(t), seen = [];
  const one = async (req) => { seen.push(req.max_tokens); return (await answers()(req)); };
  await f.go({ one, two: verdicts("allow", "allow") }, { budget: { tokens: 9000, wall_ms: 60000 } });
  assert.deepEqual(seen, [3000]);
  const unknown = await f.go({ one: answers(CLAIMS, { tokens_in: null }), two: verdicts("allow", "allow") }, { budget: { tokens: 9000, wall_ms: 60000 } });
  assert.equal(unknown.route.used.tokens, 4000);
  const over = await f.go({ one: answers(CLAIMS, { tokens_in: 9500 }), two: verdicts("allow", "allow") }, { budget: { tokens: 9000, wall_ms: 60000 } });
  assert.deepEqual([over.answer.status, over.route.reason, over.answer.claims.length], ["abstained", "budget_exceeded", 0]);
});

test("a class above the one that was stated does not reach the model, and other model bytes are refused", async (t) => {
  const f = setup(t);
  const search = async (q) => { const r = await f.source.search(q); return { ...r, items: r.items.map((x) => ({ ...x, evidence: { ...x.evidence, classification: "restricted" } })) }; };
  const strict = await f.go({ one: async () => assert.fail("asked") }, { classification: "internal", needs_review: false, source: { ...f.source, search } });
  assert.deepEqual([strict.calls, strict.answer.status, strict.route.steps.at(-1).reason], [{}, "abstained", "inference_rights_exceeded"]);
  const router = developmentRouter(checkBackends([entry("one", "author", "alpha", "c")]), "code", NOW);
  const other = await f.go({ one: answers() }, { list: [entry("one", "author", "alpha", "a")], router, needs_review: false });
  assert.equal(other.answer.status, "abstained");
  assert.deepEqual(other.calls, {});
});

test("figures come from the computed result, and the explainer cannot add one", async (t) => {
  const f = setup(t), text = "position p1, computed 2026-05-01: collateral 9000 USD, debt 6000 USD, ratio 1.5\n";
  const citation = { ...samples.evidence.citations.find((c) => c.kind === "git") ?? samples.evidence.citations[0], repo: REPO, commit: f.revision, span_sha256: sha256(text) };
  const evidence = { ...samples.evidence, admission: "admitted", kind: samples.evidence.kind === "model-output" ? "source" : samples.evidence.kind, citations: [citation], content_digest: sha256(text) };
  const claims = [{ text: "The collateral of p1 was 9000 USD on 2026-05-01.", quote: "computed 2026-05-01: collateral 9000 USD", evidence: ["E1"] }, { text: "The debt of p1 was 6500 USD.", quote: "debt 6000 USD", evidence: ["E1"] }];
  const seen = [];
  const a = await answerAs("financial-explainer", f.query("Explain the ratio of position p1"), { source: computedSource([{ evidence, text }]), infer: async (r) => { seen.push(r); return answers(claims)(r); }, ctx: f.ctx });
  assert.deepEqual([a.claims.map((c) => c.text), a.rejected_claims.map((c) => c.reason)], [[claims[0].text], ["unsupported_number"]]);
  assert.ok(seen[0].messages[0].content.includes("Do not calculate") && a.receipt.author.role === "financial-mathematician");
});

test("an edit has to fit the pinned file once, inside the scope, and is only a proposal", async () => {
  const files = new Map([["src/a.js", "const a = 1;\nconst b = 1;\n"], ["test/a.test.js", "x\n"]]), scope = { write: ["src/", "test/"], exclude: [] };
  const go = (edits, o = {}) => proposeEdits({ task: "raise a", files, scope, is_verifier: isVerifier, ...o }, { infer: async () => said({ summary: "", edits }, { tool_proposals: [{ name: "write_file" }] }) });
  const ok = await go([{ path: "src/a.js", find: "a = 1", replace: "a = 2" }]);
  assert.deepEqual([ok.status, ok.reason, ok.changes.get("src/a.js"), ok.tool_proposals_ignored], ["proposed", "not_tested", "const a = 2;\nconst b = 1;\n", 1]);
  assert.equal(files.get("src/a.js"), "const a = 1;\nconst b = 1;\n");
  const bad = async (edits, o) => (await go(edits, o)).reason;
  assert.equal(await bad([{ path: "src/a.js", find: "= 1", replace: "= 2" }]), "text_not_unique");
  assert.equal(await bad([{ path: "src/a.js", find: "c = 1", replace: "c = 2" }]), "text_not_in_file");
  assert.equal(await bad([{ path: "src/b.js", find: "c", replace: "d" }]), "file_not_given");
  assert.equal(await bad([{ path: "test/a.test.js", find: "x", replace: "y" }]), "path_out_of_scope");
  assert.equal(await bad([{ path: "src/a.js", find: "a = 1", replace: "a = 2" }], { scope: { write: ["docs/"] } }), "path_out_of_scope");
  assert.equal(await bad([{ path: "src/a.js", find: "a = 1", replace: "x\n".repeat(90) }]), "change_too_large");
  assert.equal(await bad([]), "no_change_proposed");
});

test("the port for the engineering application needs a person's approval of these exact bytes, each time", async (t) => {
  const f = setup(t), backend = { model_id: "m", model_digest: D("a"), synthetic: true, infer: answers() }, limits = { calls: 2, tokens: 5000 };
  let now = Date.parse(NOW), revoked = false;
  const decision = (o = {}) => ({ schema: "dsi.decision.v1", id: "decision.port", kind: "human-approval", subject: { kind: "contract", digest: portSubject({ ...backend, limits }) }, outcome: "allow", reason: "development", decided_by: { id: "person.owner", role: "principal-architect", kind: "human" }, policy_digest: null, evidence_ids: [], decided_at: NOW, expires_at: "2026-06-02T00:00:00.000Z", ...o });
  const open = (o = {}) => createReadOnlyPort({ backend, limits, approval: decision(), authenticate: (d) => { if (revoked) throw new Error("revoked"); return d; }, clock: () => now, ...o });
  assert.throws(() => open({ authenticate: null }), { code: "approval_not_authenticated" });
  assert.throws(() => open({ backend: null }), { code: "no_model_is_qualified" });
  for (const approval of [decision({ outcome: "deny" }), decision({ decided_by: { id: "m2", role: "principal-architect", kind: "model" } }), decision({ subject: { kind: "contract", digest: D("0") } }), decision({ expires_at: NOW }), {}]) assert.throws(() => open({ approval }), { code: "approval_not_valid" });
  assert.throws(() => open({ backend: { ...backend, model_digest: D("b") } }), { code: "approval_not_valid" });
  assert.throws(() => open({ limits: { calls: 3, tokens: 5000 } }), { code: "approval_not_valid" });
  const p = open(), a = await p.explain(f.query(), { source: f.source, ctx: f.ctx });
  assert.deepEqual([a.status, a.receipt.result, p.qualified, p.used().tokens], ["answered", "incomplete", false, 1000]);
  revoked = true;
  await assert.rejects(() => p.explain(f.query(), { source: f.source, ctx: f.ctx }), { code: "approval_not_valid" });
  revoked = false; await p.explain(f.query(), { source: f.source, ctx: f.ctx });
  await assert.rejects(() => p.explain(f.query(), { source: f.source, ctx: f.ctx }), { code: "port_limit_reached" });
  now = Date.parse("2026-06-03T00:00:00.000Z");
  assert.throws(() => open(), { code: "approval_not_valid" });
});

test("the command runs both named servers behind the gateway, prints the route, and refuses mixed options", async (t) => {
  const f = setup(t), file = path.join(f.home, "backends.json"), env = { DSI_HOME: f.home, DSI_WEBSITE_REPO: f.r.dir };
  const full = (id, use, family) => ({ ...entry(id, use, family, "a"), config: { ...DEMO_BACKEND, model_id: id, model_digest: sha256(id) } });
  writeFileSync(file, JSON.stringify([full("one", "author", "alpha"), full("two", "challenger", "beta")]));
  setSwitch(switchFile(env), "enabled");
  const answer = JSON.stringify({ claims: CLAIMS, uncertainty: [], missing: [] }), review = JSON.stringify({ verdicts: [1, 2].map((item) => ({ item, outcome: "allow", why: "" })) });
  const provider = (id) => createScriptedProvider({ model: { id, context_tokens: 32768, max_output_tokens: 2048 }, respond: () => (id === "one" ? answer : review) });
  const cli = async (...more) => { let out = ""; const code = await run(["--revision", f.revision, "--release", "none", "--repo", REPO, "--memory-bytes", "4000000000", ...more, "When do entries expire after a miss?"], { out: (s) => { out += s; } }, { env, clock: () => Date.parse(NOW), provider }); return { code, out }; };
  const r = await cli("--routed", "--backends", file);
  assert.equal(r.code, 0, r.out);
  assert.match(r.out, /\[not reviewed\]/);
  assert.match(r.out, /route: tool\.repository abstained -> development\.one answered -> development\.two agreed; model_needs_person/);
  assert.match(r.out, /unqualified development run/);
  setSwitch(switchFile(env), "stopped");
  assert.equal((await cli("--routed", "--backends", file)).code, 5);
  assert.equal((await cli("--routed")).code, 5);
  await assert.rejects(() => cli("--backends", file), { code: "options_do_not_fit" });
  await assert.rejects(() => cli("--routed", "--specialist", "independent-challenger", "--backends", file), { code: "not_an_answering_specialist" });
});

test("one backend serves several calls of a task, up to its own limit of steps", async () => {
  const provider = createScriptedProvider({ model: { id: "scripted", context_tokens: 32768, max_output_tokens: 2048 }, respond: () => "{}" }), b = createBackend(DEMO_BACKEND, { provider, max_steps: 2 });
  const go = () => b.infer({ messages: [{ role: "user", content: "x" }], schema: { type: "object" }, classification: "public", max_tokens: 1000 });
  const r = [await go(), await go(), await go()];
  b.close();
  assert.deepEqual([r[0].ok, r[1].ok, r[2].ok, provider.calls.length], [true, true, false, 2]);
  assert.notEqual(r[2].error.code, "duplicate_attempt");
});
