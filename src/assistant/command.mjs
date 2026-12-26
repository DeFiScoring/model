import { readFileSync } from "node:fs";
import { freemem } from "node:os";
import { parseArgs } from "node:util";
import { gitRead, resolveCommit } from "../git/objects.mjs";
import { pretty } from "../lib/canonical.mjs";
import { DsiError, EXIT, fail } from "../lib/errors.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { switchFile } from "../telemetry/command.mjs";
import { ask, render } from "./ask.mjs";
import { createBackend } from "./backend.mjs";
import { createGitEvidence } from "./evidence.mjs";
import { BUDGET, askRouted, checkBackends, developmentRouter, productionRouter } from "./routed.mjs";
import { exclusionFor, openSources } from "./sources.mjs";
import { SPECIALISTS } from "./specialists.mjs";

export const name = "ask";
export const summary = "Read-only question: ask --revision SHA --release ID|none [--as-of T] [--exclusion FILE] [--knowledge FILE] [--path PATH [--proposal REV]] [--backend FILE | --routed [--specialist NAME] [--backends FILE] [--no-review] [--tokens N] [--seconds N] [--memory-bytes N]] [--json] QUESTION";

const utc = (ms) => new Date(ms).toISOString();
export async function run(argv, io, { env = process.env, clock = Date.now, provider } = {}) {
  const { values: v, positionals } = parseArgs({ args: argv, allowPositionals: true, options: {
    revision: { type: "string" }, release: { type: "string" }, "as-of": { type: "string" }, path: { type: "string", multiple: true }, proposal: { type: "string", multiple: true },
    website: { type: "string" }, exclusion: { type: "string" }, knowledge: { type: "string" }, repo: { type: "string", default: "DeFiScoring/website" }, backend: { type: "string" }, json: { type: "boolean", default: false },
    routed: { type: "boolean", default: false }, specialist: { type: "string", default: "repository-analyst" }, backends: { type: "string" }, "no-review": { type: "boolean", default: false }, tokens: { type: "string" }, seconds: { type: "string" }, "memory-bytes": { type: "string" }, classification: { type: "string", default: "restricted" },
  } });
  const clone = v.website ?? env.DSI_WEBSITE_REPO ?? fail("usage", "website_clone_required", "pass --website DIR or set DSI_WEBSITE_REPO");
  if (!v.revision || !v.release) fail("usage", "revision_and_release_required");
  if (positionals.length !== 1) fail("usage", "one_question_required");
  if (!/^[0-9a-f]{40}$/.test(v.revision) || resolveCommit(clone, v.revision) !== v.revision) fail("drift", "unknown_revision");
  // --path is a plain word search over the named paths, without the index. It cannot read research.
  if (v.path && (v.release !== "none" || v.knowledge)) fail("usage", "path_search_has_no_research");
  if (v.proposal && !v.path) fail("usage", "proposal_needs_path");
  if (v.routed ? v.backend || v.path : v.backends || v["no-review"] || v.tokens || v.seconds || v["memory-bytes"]) fail("usage", "options_do_not_fit");
  const now = utc(clock());
  const { source, facts } = v.path ? { source: createGitEvidence({ clone, repo: v.repo, scope: v.path, proposals: (v.proposal ?? []).map((commit) => ({ ref: "proposal", commit })), exclusion: exclusionFor(v.exclusion, env), now }), facts: null }
    : openSources({ clone, repo: v.repo, revision: v.revision, release: v.release, exclusion_file: v.exclusion, knowledge_file: v.knowledge, env, clock, now });
  const revision_time = utc(Number(gitRead(clone, ["show", "-s", "--format=%ct", v.revision]).stdout.toString().trim()) * 1000);
  const readJson = (f) => { try { return JSON.parse(readFileSync(f, "utf8")); } catch { throw new DsiError("usage", "bad_backend_file"); } };
  const ctx = { started_at: now, clock: () => utc(clock()), revision_time, environment: { platform: process.platform, runtime: `node ${process.versions.node}`, isolation: "none", network: "unverified" } };
  const query = { question: positionals[0], repo: v.repo, revision: v.revision, release: v.release, as_of: v["as-of"] ?? null };
  if (v.routed) {
    const whole = (s, d, k = 1) => (s === undefined ? d : /^[1-9]\d{0,14}$/.test(s) ? Number(s) * k : fail("usage", "bad_budget"));
    const budget = { tokens: whole(v.tokens, BUDGET.tokens), wall_ms: whole(v.seconds, BUDGET.wall_ms, 1000) }, open = new Map();
    const list = v.backends ? checkBackends(readJson(v.backends)) : [], router = list.length ? developmentRouter(list, SPECIALISTS[v.specialist]?.kind ?? fail("usage", "unknown_specialist"), now) : productionRouter();
    // A backend is opened only when the router has chosen it.
    const backend_of = (id) => { const c = list.find((b) => b.config.model_id === id)?.config; if (!c) return null; if (!open.has(id)) open.set(id, createBackend(c, { switch_file: switchFile(env), state_dir: storeDir("attempts", env), provider: provider?.(id) })); return open.get(id); };
    try {
      const r = await askRouted(query, { source, facts, router, specialist: v.specialist, backend_of, budget, budget_bytes: whole(v["memory-bytes"], freemem()), needs_review: !v["no-review"], classification: v.classification, at: now, ctx });
      const path = r.route.steps.map((s) => `${s.route} ${s.status}${s.reason && s.status !== "answered" && s.kind !== "tool" ? ` (${s.reason})` : ""}`).join(" -> ") || "none";
      io.out(v.json ? pretty(r) : `${render(r.answer)}route: ${path}; ${r.route.reason}; ${r.route.used.tokens} of ${budget.tokens} tokens\n${r.qualification === "no_model_used" ? "" : "This was an unqualified development run. Its claims need a person.\n"}`);
      return r.answer.status === "answered" ? EXIT.ok : EXIT.abstained;
    } finally { for (const b of open.values()) b?.close(); }
  }
  const config = v.backend ? readJson(v.backend) : null;
  const backend = config && createBackend(config, { switch_file: switchFile(env), state_dir: storeDir("attempts", env), provider });
  try {
    const a = await ask(query, { source, facts, infer: backend?.infer ?? null, ctx });
    io.out(v.json ? pretty(a) : render(a));
    return a.status === "answered" ? EXIT.ok : EXIT.abstained;
  } finally { backend?.close(); }
}
