// One model for everything against bounded specialist routing, with the same total budget for each question (#29, #32).
//
//   node benchmarks/scaling/specialists.mjs                 simulated models with stated error rates
//   node benchmarks/scaling/specialists.mjs --spec SPEC     a real server with random weights: time and tokens only
//
// The simulated rows show what the rules, the index and a challenger do with mistakes of an assumed rate. They cannot show
// how often a real model makes them. Random weights give real times and no quality. Neither qualifies anything.
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { parseArgs } from "node:util";
import { ask } from "../../src/assistant/ask.mjs";
import { createBackend } from "../../src/assistant/backend.mjs";
import { askRouted, checkBackends, developmentRouter } from "../../src/assistant/routed.mjs";
import { openSources } from "../../src/assistant/sources.mjs";
import { metered } from "../../src/assistant/specialists.mjs";
import { buildIndex } from "../../src/index/index.mjs";
import { saveIndex } from "../../src/index/store.mjs";
import { createSupervisor } from "../../src/inference/supervisor.mjs";
import { digest, pretty } from "../../src/lib/canonical.mjs";
import { percentile } from "../../src/telemetry/economics.mjs";

const NOW = "2026-06-01T00:00:00.000Z", REPO = "example/product", D = (c) => c.repeat(64), round = (x) => Math.round(x * 10) / 10;
export const BUDGET = Object.freeze({ tokens: 18_000, wall_ms: 60_000 });
const FILES = {
  "docs/cache.md": "# Cache\n\nCache entries expire after 300 seconds. A miss returns null, and a failed read raises an error.\n",
  "docs/oracle.md": "# Oracle\n\nA price older than 3600 seconds is stale. A stale price pauses new borrows. Repayments stay open.\n",
  "docs/fees.md": "# Fees\n\nThe swap fee is 30 bps. The treasury receives 5 bps of it.\n",
  "docs/votes.md": "# Votes\n\nA proposal needs a turnout of at least 4 percent. Voting stays open for 72 hours.\n",
  "src/cache.js": "export function readCache(key) {\n  return key;\n}\n", "src/use.js": "import { readCache } from \"./cache.js\";\nexport function load(id) {\n  return readCache(id);\n}\n", "test/cache.test.js": "import { readCache } from \"../src/cache.js\";\nreadCache(1);\n",
};
/** A question, a claim that is right, and wrong ones. caught: whether a fixed rule can see the mistake. */
const TASKS = [
  { q: "When do cache entries expire?", quote: "Cache entries expire after 300 seconds.", right: "Cache entries last for 5 minutes.", wrong: ["Cache entries last for 300 minutes.", "Cache entries last for at most 300 seconds without a read."] },
  { q: "What does a failed cache read do?", quote: "a failed read raises an error", right: "A failed read raises an error.", wrong: ["A failed read returns the same value as a miss.", "A failed read always deletes the entry."] },
  { q: "When is an oracle price stale?", quote: "A price older than 3600 seconds is stale.", right: "A price is stale when it is older than one hour.", wrong: ["A price is stale when it is older than one day.", "A price is stale when the oracle owner says so."] },
  { q: "What does a stale oracle price pause?", quote: "A stale price pauses new borrows.", right: "New borrows pause while the price is stale.", wrong: ["Every action pauses while the price is stale.", "Repayments pause while the price is stale."] },
  { q: "How large is the swap fee?", quote: "The swap fee is 30 bps.", right: "The swap fee is 0.3%.", wrong: ["The swap fee is 3%.", "The swap fee goes to the treasury in full."] },
  { q: "Which part of the swap fee does the treasury receive?", quote: "The treasury receives 5 bps of it.", right: "The treasury receives 5 bps of the swap fee.", wrong: ["The treasury receives 30 bps of the swap fee.", "Liquidity providers receive 5 bps of the swap fee."] },
  { q: "Which turnout does a proposal need?", quote: "A proposal needs a turnout of at least 4 percent.", right: "The turnout of a proposal has to reach 4 percent or more.", wrong: ["The turnout of a proposal can be at most 4 percent.", "The votes in favour have to reach 4 percent or more."] },
  { q: "How long does voting stay open?", quote: "Voting stays open for 72 hours.", right: "Voting stays open for three days.", wrong: ["Voting stays open for 72 days.", "The proposal runs after voting has been open for 72 hours."] },
  { q: "Who calls `readCache`?", index: "src/use.js" }, { q: "Where is `readCache` defined?", index: "src/cache.js" }, { q: "Where is `writeCache` defined?", index: null },
];
const right_ones = new Set(TASKS.map((t) => t.right).filter(Boolean));

export function workspace() {
  const root = mkdtempSync(path.join(os.tmpdir(), "dsi-specialists-")), clone = path.join(root, "repo"), home = path.join(root, "home");
  const env = { PATH: process.env.PATH, HOME: "/nonexistent", GIT_CONFIG_NOSYSTEM: "1", GIT_AUTHOR_NAME: "S", GIT_AUTHOR_EMAIL: "s@example.invalid", GIT_COMMITTER_NAME: "S", GIT_COMMITTER_EMAIL: "s@example.invalid", GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z", GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z" };
  const git = (...a) => execFileSync("git", ["-C", clone, ...a], { encoding: "utf8", env }).trim();
  mkdirSync(clone); git("init", "-q", "-b", "main");
  for (const [f, text] of Object.entries(FILES)) { mkdirSync(path.dirname(path.join(clone, f)), { recursive: true }); writeFileSync(path.join(clone, f), text); }
  git("add", "-A"); git("commit", "-q", "-m", "made up");
  const revision = git("rev-parse", "HEAD");
  saveIndex(path.join(home, "code-index"), buildIndex({ repo: clone, name: REPO, rev: revision }));
  mkdirSync(path.join(home, "research")); writeFileSync(path.join(home, "research", "exclusion.v1.json"), '{"version":"bench","ids":[],"digests":[],"families":[]}');
  const sources = openSources({ clone, repo: REPO, revision, release: "none", env: { DSI_HOME: home }, clock: () => Date.parse(NOW), now: NOW, limit: 4 });
  const ctx = { started_at: NOW, clock: () => NOW, revision_time: "2026-01-01T00:00:00.000Z", environment: { platform: process.platform, runtime: `node ${process.versions.node}`, isolation: "none", network: "unverified" } };
  return { ...sources, revision, ctx, close: () => rmSync(root, { recursive: true, force: true }) };
}

/** What a person would see: right claims, wrong claims, and how many of them they have to read. */
function judge(task, a) {
  if ("index" in task) {
    const files = a.evidence.flatMap((e) => e.citations.map((c) => c.path)), right = task.index === null ? a.status === "abstained" : a.status === "answered" && a.facts.length > 0 && files.includes(task.index);
    // A model claim about a name that does not exist, or about its place, is wrong here.
    return { right: Number(right), wrong: a.claims.length, to_read: a.claims_to_review, abstained: a.status === "abstained" };
  }
  return { right: a.claims.filter((c) => right_ones.has(c.text)).length, wrong: a.claims.filter((c) => !right_ones.has(c.text)).length, to_read: a.claims_to_review, abstained: a.status === "abstained" };
}
const query = (w, t) => ({ question: t.q, repo: REPO, revision: w.revision, release: "none", as_of: null });
const entry = (id, use, family, c) => ({ id, use, family, config: { allow_unqualified: true, model_id: `m-${id}`, model_digest: D(c), context_tokens: 16384, memory_bytes: 1e9 } });

/** Both arms over all tasks. author and challenger: ({ messages, schema, ... }) -> gateway result. */
export async function compare(w, { author, challenger, repeats = 1 }) {
  const list = [entry("author", "author", "alpha", "a"), entry("challenger", "challenger", "beta", "b")], router = developmentRouter(checkBackends(list), "code", NOW);
  const arms = { single_model: [], single_model_with_index: [], routed_specialists: [] };
  for (let n = 0; n < repeats; n++) for (const task of TASKS) {
    // The second arm shows how much of a difference comes from the index and not from the specialists.
    for (const [arm, facts] of [["single_model", null], ["single_model_with_index", w.facts]]) {
      const t0 = performance.now(), m = metered(author, { tokens: BUDGET.tokens, wall_ms: BUDGET.wall_ms }), a = await ask(query(w, task), { source: w.source, facts, infer: m.infer, ctx: w.ctx });
      arms[arm].push({ ...judge(task, a), tokens: m.tokens(), ms: performance.now() - t0, calls: m.calls(), stop: a.abstention_reason });
    }
    const t0 = performance.now(); let calls = 0;
    const r = await askRouted(query(w, task), { source: w.source, facts: w.facts, router, backend_of: (id) => ({ model_digest: id === "m-author" ? D("a") : D("b"), infer: (q) => { calls++; return (id === "m-author" ? author : challenger)(q); } }), budget: BUDGET, budget_bytes: 8e9, at: NOW, ctx: w.ctx });
    arms.routed_specialists.push({ ...judge(task, r.answer), tokens: r.route.used.tokens, ms: performance.now() - t0, calls, stop: r.route.steps.map((x) => x.reason).filter(Boolean).at(-1) ?? null });
  }
  const sum = (rows, k) => rows.reduce((s, r) => s + (r[k] === null ? NaN : Number(r[k])), 0), all = (x) => (Number.isFinite(x) ? x : null);
  return Object.fromEntries(Object.entries(arms).map(([k, rows]) => [k, { questions: rows.length, answered_right: rows.filter((r) => r.right > 0 && r.wrong === 0).length, with_a_wrong_claim: rows.filter((r) => r.wrong > 0).length, abstained: sum(rows, "abstained"), claims_for_a_reader: sum(rows, "to_read"), model_calls: sum(rows, "calls"), reasons: Object.fromEntries([...new Set(rows.map((r) => r.stop).filter(Boolean))].sort().map((k) => [k, rows.filter((r) => r.stop === k).length])), tokens: all(sum(rows, "tokens")), ms_p50: round(percentile(rows.map((r) => r.ms), 50)), ms_p95: round(percentile(rows.map((r) => r.ms), 95)) }]));
}

/** A stand-in that makes mistakes at a stated rate. The order of its mistakes is fixed. */
export function simulated({ author_error, challenger_misses, challenger_false_alarm, seed = 1 }) {
  let s = seed; const chance = () => (s = (Math.imul(s, 1103515245) + 12345) & 0x7fffffff) / 0x80000000;
  const reply = (json, messages) => { const text = JSON.stringify(json); return { ok: true, json, run: { synthetic: true, model_digest: D("a") }, tool_proposals: [], tokens_in: Math.ceil(messages.reduce((n, m) => n + m.content.length, 0) / 4), tokens_out: Math.ceil(text.length / 4) }; };
  return {
    async author({ messages }) {
      const body = messages.at(-1).content, q = body.slice(body.lastIndexOf("Question: ") + 10), t = TASKS.find((x) => x.q === q), wrong = chance() < author_error, which = chance() < 0.5 ? 0 : 1;
      if ("index" in t) {
        const m = /<evidence label="(E\d+)"[^>]*>\n([^\n]{8,200})/.exec(body);
        return reply({ claims: wrong && m ? [{ text: "The function is defined in this file.", evidence: [m[1]], quote: m[2] }] : [], uncertainty: [], missing: [] }, messages);
      }
      const label = [...body.matchAll(/<evidence label="(E\d+)"[^>]*>\n([\s\S]*?)\n<\/evidence>/g)].find((m) => m[2].includes(t.quote))?.[1];
      return reply({ claims: label ? [{ text: wrong ? t.wrong[which] : t.right, evidence: [label], quote: t.quote }] : [], uncertainty: [], missing: [] }, messages);
    },
    async challenger({ messages }) {
      const claims = [...messages.at(-1).content.matchAll(/^Claim: (.*)$/gm)].map((m) => m[1]);
      return reply({ verdicts: claims.map((c, i) => ({ item: i + 1, outcome: chance() < (right_ones.has(c) ? challenger_false_alarm : 1 - challenger_misses) ? "deny" : "allow", why: "" })) }, messages);
    },
  };
}

export const ASSUMED = Object.freeze([[0.1, 0.3, 0.05], [0.3, 0.3, 0.05], [0.3, 0.8, 0.2], [0.6, 0.3, 0.05]].map(([author_error, challenger_misses, challenger_false_alarm]) => ({ author_error, challenger_misses, challenger_false_alarm })));
async function onServer(w, spec) {
  // One slot with room for a whole prompt. Both roles use the same random weights, so this measures cost and nothing else.
  const m = { ...spec.models[0], max_output_tokens: 256, target: { ...spec.models[0].target, context_tokens: 16384, parallel: 1 } };
  const sup = createSupervisor({ models: [m], budget_bytes: m.required_bytes }), t0 = performance.now(), lease = await sup.acquire(m.model_id), load_ms = performance.now() - t0;
  // A backend has the budget of one task, so every question gets its own.
  const open = () => createBackend({ allow_unqualified: true, model_id: m.model_id, model_digest: m.weights_sha256, context_tokens: 16384, max_output_tokens: 256, shared_bytes: m.required_bytes, own_bytes_per_token: 1, memory_bytes: m.required_bytes * 2 }, { provider: Object.assign(lease.provider, {}), timeout_ms: 30_000, max_steps: 200 });
  const infer = async (q) => { const b = open(); try { const r = await b.infer({ ...q, classification: "public" }); if (!r.ok && process.env.DEBUG) console.error(r.error); return r; } finally { b.close(); } };
  try { return { load_ms: round(load_ms), quality: null, arms: await compare(w, { author: infer, challenger: infer }) }; } finally { await lease.release(); await sup.close(); }
}

if (process.argv[1]?.endsWith("benchmarks/scaling/specialists.mjs")) {
  const { values: v } = parseArgs({ options: { spec: { type: "string" } } }), w = workspace();
  try {
    const out = { schema: "dsi.specialist-bench.v1", budget_per_question: BUDGET, tasks: TASKS.length };
    if (v.spec) { const r = await onServer(w, JSON.parse(readFileSync(v.spec, "utf8"))); for (const a of Object.values(r.arms)) { delete a.answered_right; delete a.with_a_wrong_claim; delete a.claims_for_a_reader; } Object.assign(out, { evidence: "measured", weights: "random", ...r }); }
    else { out.evidence = "simulated"; out.rows = []; for (const a of ASSUMED) { const r = await compare(w, { ...simulated(a), repeats: 20 }); for (const x of Object.values(r)) { delete x.ms_p50; delete x.ms_p95; } out.rows.push({ assumed: a, arms: r }); } }
    process.stdout.write(pretty({ ...out, digest: digest(out) }));
  } finally { w.close(); }
}
