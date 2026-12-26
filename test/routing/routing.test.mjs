import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compareArms, recommend, rollbackReason, runSolo, runTeam, signTest } from "../../src/routing/compare.mjs";
import { consentSubject, createHosted, payloadProblems } from "../../src/routing/hosted.mjs";
import { createRouteCache, createRouter, dispatch } from "../../src/routing/router.mjs";
import { run } from "../../src/routing/command.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { samples } from "../support/samples.mjs";
import { ask, entry, rig, task } from "../inference/support.mjs";

const AT = "2026-06-01T00:00:00Z", LATER = "2027-01-01T00:00:00Z", D = "1".repeat(64);
const policy = JSON.parse(readFileSync(new URL("../../src/routing/policy.v1.json", import.meta.url), "utf8"));
const model = (candidate, kinds, o = {}) => ({ candidate, model_id: candidate, digest: D, qualification_version: 2, revoked: false, qualified: Object.fromEntries(kinds.map((k) => [k, { evidence_ref: "synthetic", expires_at: LATER }])), max_context_tokens: 32768, required_bytes: 100, cost_per_accepted_micros: null, ...o });
const t = (o = {}) => ({ kind: "code", risk: "low", classification: "internal", context_tokens: 1000, ...o });
const choose = (registry, tk = t(), o = {}, ctx = {}) => createRouter({ policy, registry, ...o }).choose(tk, { at: AT, budget_bytes: 1000, ...ctx });
const Q27 = "qwen3.8-27b-q4", Q35 = "qwen3.6-35b-a3b-q4km", DEV = "devstral-small-2-24b-q4km";

test("today every model route abstains and says why", () => {
  for (const kind of ["triage", "code", "reasoning", "research", "embedding", "reranking"]) {
    const d = choose([], t({ kind }));
    assert.equal(d.decision, "abstain");
    assert.ok(d.considered.length && d.considered.every((c) => c.gate === "not_registered"), kind);
  }
  assert.equal(choose([], t({ kind: "financial_mathematics" })).considered[0].gate, "tool_not_installed");
  assert.equal(choose([], t({ kind: "poetry" })).reason, "unknown_task_kind");
  let out = "";
  assert.equal(run(["--kind", "code"], { out: (s) => { out += s; } }), 5);
  assert.equal(JSON.parse(out).reason, "no_qualified_route");
});

test("a deterministic tool wins over models, then the lowest measured cost", () => {
  const p = structuredClone(policy); p.routes.find((r) => r.id === "local.code").kinds.push("lookup");
  const r = createRouter({ policy: p, registry: [model(Q27, ["lookup"])], tools: ["repository-index"] }).choose(t({ kind: "lookup" }), { at: AT, budget_bytes: 1000 });
  assert.deepEqual([r.route, r.reason, r.model_id], ["tool.repository", "deterministic_tool", null]);
  const c = (a, b) => choose([model(Q27, ["code"], { cost_per_accepted_micros: a, required_bytes: 200 }), model(Q35, ["code"], { cost_per_accepted_micros: b, required_bytes: 300 })]).model_id;
  assert.equal(c(20, 10), Q35);
  assert.equal(c(20, null), Q27, "an unmeasured cost does not beat a measured one");
  assert.equal(c(null, null), Q27, "without costs the smaller model wins");
});

test("each gate stops a route by itself", () => {
  const gate = (o, tk, r = {}, ctx = {}) => choose([model(Q27, ["code"], o)], t(tk), r, ctx).considered.find((c) => c.route === "local.code").gate;
  assert.equal(gate({}), null);
  assert.equal(gate({ revoked: true }), "revoked");
  assert.equal(gate({ digest: null }), "digest_unknown");
  assert.equal(gate({ qualified: {} }), "not_qualified_for_task");
  assert.equal(gate({ qualified: { code: { evidence_ref: "x", expires_at: AT } } }), "qualification_expired");
  assert.equal(gate({ qualified: { code: { evidence_ref: "x" } } }), "qualification_expired");
  assert.equal(gate({}, { context_tokens: 99999 }), "context");
  assert.equal(gate({ required_bytes: 1001 }), "memory");
  assert.equal(gate({}, {}, {}, { budget_bytes: null }), "memory_unknown");
  assert.equal(gate({}, { classification: "restricted" }), "rights");
  assert.equal(gate({}, { classification: "secret" }), "rights");
  assert.equal(gate({}, { risk: "high" }), "risk");
  assert.equal(gate({}, {}, { min_qualification: { [Q27]: 3 } }), "qualification_downgrade");
});

test("an alias, an unqualified named model and an older policy are refused", () => {
  const reg = [model(Q27, ["code"]), model(Q35, [])];
  assert.equal(choose(reg, t({ model_id: "qwen-latest" })).reason, "unapproved_alias");
  assert.equal(choose(reg, t({ model_id: Q35 })).reason, "requested_model_not_qualified");
  assert.equal(choose(reg, t({ model_id: Q27 })).model_id, Q27);
  assert.throws(() => createRouter({ policy, registry: [], min_policy_version: policy.version + 1 }), { code: "policy_downgrade" });
  assert.throws(() => createRouter({ policy: { ...policy, routes: [policy.routes[0], policy.routes[0]] }, registry: [] }), { code: "duplicate_route" });
});

test("a reviewer comes from another model family than the author", () => {
  const reg = [model(DEV, ["independent_review"])];
  assert.equal(choose(reg, t({ kind: "independent_review", author_family: "qwen" })).model_id, DEV);
  assert.equal(choose(reg, t({ kind: "independent_review", author_family: "mistral" })).decision, "abstain");
  assert.equal(choose(reg, t({ kind: "independent_review" })).decision, "abstain");
});

test("dispatch runs the chosen model or nothing", async () => {
  const p = structuredClone(policy); p.routes.find((r) => r.id === "local.triage").candidate = "tiny";
  const go = async (registry, gw) => { const g = rig(gw); return [await dispatch({ router: createRouter({ policy: p, registry }), gateway: g.gateway, task: { ...task(), context_tokens: 10 }, request: ask(), at: AT, budget_bytes: 1000 }), g.provider.calls.length]; };
  const [ok, n] = await go([model("tiny", ["triage"])]);
  assert.deepEqual([ok.result.ok, ok.result.model_id, n], [true, "tiny", 1]);
  const [none, z] = await go([]);
  assert.deepEqual([none.decision.decision, none.result, z], ["abstain", null, 0]);
  const [bytes, w] = await go([model("tiny", ["triage"], { digest: "2".repeat(64) })]);
  assert.deepEqual([bytes.result.error.code, w], ["backend_identity_mismatch", 0]);
  const [differs, y] = await go([model("tiny", ["triage"])], { gateway: { registry: [entry("other")] } });
  assert.deepEqual([differs.result.error.code, y], ["no_qualified_route", 0]);
});

test("a changed policy, model, revision or payload misses the cache", () => {
  const cache = createRouteCache(), decision = choose([model(Q27, ["code"])]);
  const k = { decision, revision: "a", payload_digest: D };
  cache.put(k, "x");
  assert.equal(cache.get(k), "x");
  const p2 = createRouter({ policy: { ...policy, version: policy.version + 1 }, registry: [model(Q27, ["code"])] }).choose(t(), { at: AT, budget_bytes: 1000 });
  for (const other of [{ decision: p2 }, { decision: { ...decision, model_digest: "2".repeat(64) } }, { revision: "b" }, { payload_digest: "2".repeat(64) }]) assert.equal(cache.get({ ...k, ...other }), null);
});

const req = (o = {}) => ({ destination: "api.example.com", model_id: "example/model-2026-01-01", payload: "Explain this synthetic function.", purpose: "second_opinion", terms_digest: D, token_cap: 1000, cash_cap_micros: 5000, currency: "USD", expires_at: "2026-06-02T00:00:00Z", policy_digest: D, ...o });
const approve = (r, o = {}) => ({ ...samples.decision, subject: { kind: "permission", digest: digest(consentSubject(r)) }, decided_at: "2026-05-31T00:00:00Z", expires_at: "2026-06-03T00:00:00Z", ...o });
const stub = (reply = {}) => { const calls = []; return { stub: true, calls, async send(x) { calls.push(x); if (reply instanceof Error) throw reply; if (reply === "hang") return new Promise(() => {}); return { model_id: x.model_id, tokens: 10, cost_micros: 5, text: "ok", ...reply }; } }; };
const send = async (r, { transport = stub(), decision = approve(r), classification = "public", price = 1000, at = AT, enabled = true, policy_digest = D, host } = {}) => {
  const h = host ?? createHosted({ enabled, transport, policy_digest });
  const out = await h.send(r, { decision, classification, price_micros_per_1k_tokens: price, at, timeout_ms: 30 });
  return { ...out, calls: transport?.calls?.length ?? 0 };
};

test("a hosted transfer is off by default and real transports are refused even with approval", async () => {
  const r = req();
  assert.equal((await createHosted({ policy_digest: D }).send(r, { decision: approve(r), classification: "public", price_micros_per_1k_tokens: 1, at: AT })).code, "hosted_disabled");
  let called = false;
  assert.equal((await send(r, { transport: { send() { called = true; } } })).code, "real_transfer_not_authorized");
  assert.equal((await send(r, { transport: null })).code, "real_transfer_not_authorized");
  assert.equal(called, false);
});

test("consent covers one exact transfer, once", async () => {
  const r = req(), good = await send(r);
  assert.deepEqual([good.ok, good.stub, good.calls], [true, true, 1]);
  const consent = approve(r);
  for (const change of [{ payload: "Explain another function." }, { destination: "api.example.org" }, { model_id: "example/model-2026-02-01" }, { purpose: "embedding" }, { terms_digest: "2".repeat(64) }, { token_cap: 1001 }, { cash_cap_micros: 5001 }, { expires_at: "2026-06-02T01:00:00Z" }]) {
    const out = await send(req(change), { decision: consent });
    assert.deepEqual([out.code, out.calls], ["subject_changed", 0], JSON.stringify(change));
  }
  assert.equal((await send(r, { policy_digest: "2".repeat(64) })).code, "policy_changed");
  assert.equal((await send(r, { at: "2026-06-02T00:00:00Z" })).code, "consent_expired");
  assert.equal((await send(r, { decision: approve(r, { expires_at: "2026-05-31T12:00:00Z" }) })).code, "decision_expired");
  assert.equal((await send(r, { decision: approve(r, { decided_by: samples.decision.decided_by, outcome: "deny" }) })).code, "not_allowed");
  assert.equal((await send(r, { decision: approve(r, { decided_by: { id: "model.local", role: "human-owner", kind: "model" } }) })).code, "invalid_decision");
  assert.equal((await send(r, { decision: null })).code, "invalid_decision");
  const transport = stub(), host = createHosted({ enabled: true, transport, policy_digest: D });
  await send(r, { host, transport });
  assert.equal((await send(r, { host, transport })).code, "consent_already_used");
});

test("private sources, sensitive payloads and unknown prices are refused before sending", async () => {
  for (const classification of ["internal", "restricted", undefined]) if (classification) assert.deepEqual([(await send(req(), { classification })).code, (await send(req(), { classification })).calls], ["source_is_not_public", 0]);
  const cases = { email: "mail a.person@example.com", wallet_or_key: `0x${"a".repeat(40)}`, credential: "api_key: abcdefghijk", private_path: "/home/someone/x", private_address: "10.0.0.1", private_key: ["-----BEGIN", "PRIVATE KEY-----"].join(" ") };
  for (const [name, payload] of Object.entries(cases)) { assert.ok(payloadProblems(payload).includes(name), name); assert.match((await send(req({ payload }))).code, /^payload_/); }
  assert.deepEqual(payloadProblems("Explain this function."), []);
  assert.equal((await send(req(), { price: null })).code, "price_unknown");
  assert.equal((await send(req(), { price: 6000 })).code, "cash_cap_too_low");
  assert.throws(() => consentSubject(req({ model_id: "example/model-latest" })), { code: "exact_model_required" });
  assert.throws(() => consentSubject(req({ destination: "localhost" })), { code: "bad_destination" });
  assert.throws(() => consentSubject(req({ token_cap: 0 })), { code: "caps_required" });
});

test("a timeout, an outage, a substituted model and a cap breach are failures that are not retried", async () => {
  const cases = [["hang", "provider_timeout"], [new Error("down"), "provider_unavailable"], [{ model_id: "other" }, "another_model_answered"], [{ tokens: 1001 }, "cap_exceeded"], [{ cost_micros: 5001 }, "cap_exceeded"], [{ tokens: null }, "usage_missing"]];
  for (const [reply, code] of cases) { const out = await send(req(), { transport: stub(reply) }); assert.deepEqual([out.ok, out.code, out.sent, out.calls], [false, code, true, 1]); }
});

const budget = { tokens: 100, wall_ms: 1000 };
const row = (arm, i, accepted, o = {}) => ({ arm, case_id: `c${i}`, split: "development", evidence: "measured", accepted, reviewer_independent: true, budget, tokens: 90, wall_ms: 900, energy_wh: 1, review_minutes: 5, peak_bytes: 10, ...o });
const pairs = (n, a, b, o = {}) => Array.from({ length: n }, (_, i) => [row("solo", i, a(i), o), row("team", i, b(i), o)]).flat();

test("the comparison is paired, equally budgeted and limited to development cases", () => {
  const rows = pairs(40, (i) => i < 20, (i) => i < 32);
  const c = compareArms(rows, ["solo", "team"], { expected_cases: 40 });
  assert.deepEqual([c.solo.accepted, c.team.accepted, c.only.team, c.only.solo, c.acceptance_difference], [20, 32, 12, 0, 0.3]);
  assert.ok(Math.abs(c.p_value - 2 * 0.5 ** 12) < 1e-12);
  assert.equal(c.solo.tokens_per_accepted, 180);
  const bad = (rs, code, n = 40) => assert.throws(() => compareArms(rs, ["solo", "team"], { expected_cases: n }), { code });
  bad(rows.slice(1), "cases_missing"); bad(rows, "cases_missing", 41); bad([...rows, rows[0]], "duplicate_row");
  bad([{ ...rows[0], split: "holdout" }, ...rows.slice(1)], "only_development_cases");
  bad([{ ...rows[0], budget: { tokens: 200, wall_ms: 1000 } }, ...rows.slice(1)], "budgets_differ");
  const over = compareArms([{ ...rows[0], tokens: 101 }, { ...rows[2], reviewer_independent: false }, rows[1], rows[3], ...rows.slice(4)], ["solo", "team"], { expected_cases: 40 });
  assert.equal(over.solo.accepted, 18, "over budget or self-reviewed work is not accepted");
  assert.equal(compareArms(pairs(5, () => false, () => true), ["solo", "team"], { expected_cases: 5 }).solo.tokens_per_accepted, null);
  assert.deepEqual([signTest(0, 0), signTest(1, 1), signTest(0, 5)], [1, 1, 0.0625]);
});

test("a recommendation needs measured evidence, a clear gain and no extra review load", () => {
  const rec = (rows, n) => recommend(compareArms(rows, ["solo", "team"], { expected_cases: n }), { policy, challenger_arm: "team", version: 1 });
  const good = rec(pairs(40, (i) => i < 20, (i) => i < 32), 40);
  assert.deepEqual([good.action, good.reasons, good.needs], ["propose_change", [], "human_approval"]);
  assert.deepEqual(rec(pairs(40, (i) => i < 20, (i) => i < 32, { evidence: "synthetic" }), 40).reasons, ["evidence_is_synthetic"]);
  assert.ok(rec(pairs(5, () => false, () => true), 5).reasons.includes("too_few_cases"));
  assert.ok(rec(pairs(40, () => true, () => true), 40).reasons.includes("no_clear_gain"));
  assert.ok(rec(pairs(40, (i) => i < 20, (i) => i < 32).map((r) => (r.arm === "team" ? { ...r, review_minutes: 15 } : r)), 40).reasons.includes("more_review_per_accepted_task"));
  assert.ok(rec(pairs(40, (i) => i < 20, (i) => i < 32, { review_minutes: null }), 40).reasons.includes("review_load_unknown"));
  assert.equal(rollbackReason(good, { accepted: 7, total: 20 }), "acceptance_dropped");
  assert.equal(rollbackReason(good, { accepted: 9, total: 20 }), null);
  assert.equal(rollbackReason(good, { accepted: 0, total: 5 }), null);
  assert.equal(rollbackReason(good, { accepted: 5, total: 5, events: ["model_revoked"] }), "model_revoked");
});

test("reviewers work apart, share the solo budget and their contribution is traced", async () => {
  const seen = [];
  const w = (id, family, answer) => ({ id, family, async run(x) { seen.push({ id, answers: x.answers, budget: x.budget }); x.sources.push("changed"); return { answer: typeof answer === "function" ? answer(x) : answer, tokens: 10, wall_ms: 5 }; } });
  const sources = ["s"], base = { question: "q", sources, budget: { tokens: 90, wall_ms: 30 } };
  const team = await runTeam({ ...base, reviewers: [w("r1", "a", "x"), w("r2", "b", "y")], adjudicator: w("adj", "a", (x) => x.answers[1]) });
  assert.deepEqual([team.answer, team.tokens, team.attribution], ["y", 30, { reviewers_agreed: false, final_from: "r2" }]);
  assert.deepEqual(seen.map((s) => [s.answers, s.budget.tokens]), [[undefined, 30], [undefined, 30], [["x", "y"], 30]]);
  assert.deepEqual(sources, ["s"]);
  await assert.rejects(runTeam({ ...base, reviewers: [w("r1", "a", 1), w("r2", "a", 1)], adjudicator: w("adj", "a", 1) }), { code: "reviewers_not_independent" });
  await assert.rejects(runTeam({ ...base, reviewers: [w("r1", "a", 1), w("r1", "b", 1)], adjudicator: w("adj", "a", 1) }), { code: "three_workers_required" });
  assert.equal((await runSolo({ ...base, worker: w("s", "a", "z") })).answer, "z");
});
