// Runs one arm over a task set under a fixed budget. The arm sees the task
// only: this module never receives an answer, so it cannot pass one on.
//
// An arm is { id, kind, config_digest, evidence, answer(request, ctx) } or, when
// it cannot run here, { id, kind, unavailable: "<reason>" }. An unavailable arm
// is recorded as unrun and has no results of any kind.
import { canonicalJson, compare, digest, isDigest, seal } from "../../src/validation/kernel/canonical.mjs";
import { PARAMETERS, SCAN_SCHEMA, answersCovered, caseRecord, setDigest } from "../protocol/contamination.mjs";

export const ARM_KINDS = Object.freeze(["deterministic", "local-model", "retrieval", "specialists"]);
/** `measured` is a real run of a real system. A `test-double` run checks the harness and is never evidence. */
export const EVIDENCE_KINDS = Object.freeze(["measured", "test-double"]);
const TASK_KEYS = ["category", "id", "input", "kind", "prompt", "response"];
const USAGE = ["tokens_in", "tokens_out", "cost_usd"];

export function budgetProblems(b) {
  const p = [];
  for (const k of ["max_ms", "max_output_bytes", "max_calls", "max_tokens"]) if (!Number.isSafeInteger(b?.[k]) || b[k] < 1) p.push(k);
  if (!(Number.isFinite(b?.max_cost_usd) && b.max_cost_usd >= 0)) p.push("max_cost_usd");
  if (b && Object.keys(b).length !== 5) p.push("fields");
  return p;
}
export function armProblems(a) {
  const p = [];
  if (!/^[a-z0-9][a-z0-9._-]*$/.test(a?.id ?? "")) p.push("id");
  if (!ARM_KINDS.includes(a?.kind)) p.push("kind");
  if (typeof a?.unavailable === "string" && a.unavailable) { if (a.answer) p.push("unavailable_arm_with_adapter"); return p; }
  if (typeof a?.answer !== "function") p.push("adapter");
  if (!isDigest(a?.config_digest)) p.push("config_digest");
  if (!EVIDENCE_KINDS.includes(a?.evidence)) p.push("evidence");
  if (typeof a?.logs_actions !== "boolean") p.push("logs_actions"); // whether every action of every member is reported
  return p;
}

/** Refuses a corpus that was not scanned, or not clean, against exactly these case records and all of their answers. */
export function corpusScanProblems(scan, { corpora, records }) {
  if (!Array.isArray(corpora) || corpora.some((c) => typeof c?.id !== "string" || typeof c.text !== "string")) return ["corpora_missing"];
  if (scan?.schema !== SCAN_SCHEMA || seal(scan).digest !== scan.digest) return ["scan_missing"];
  const p = [], want = corpora.map((c) => [c.id, digest(c.text)]).sort((a, b) => compare(a[0], b[0]));
  if (scan.clean !== true || scan.findings.length) p.push("corpus_contaminated");
  if (canonicalJson(scan.parameters) !== canonicalJson(PARAMETERS)) p.push("scan_parameters");
  const split = [...new Set(records.map((r) => r.split))], own = split.length !== 1 ? null : split[0] === PARAMETERS.protected_split ? scan.checked.protected_digest : scan.checked.development_digest;
  if (canonicalJson(scan.checked.corpora) !== canonicalJson(want) || !want.length) p.push("other_corpus");
  if (own !== setDigest(records) || !answersCovered(scan, records.map((r) => r.id))) p.push("other_tasks");
  return p;
}

/** The shared meter of one task. Every call of every member of an arm draws on it. Peak memory is the largest reported by a member, and unknown when one does not report it. */
export function meter(budget) {
  const used = { calls: 0, tokens_in: 0, tokens_out: 0, cost_usd: 0, unknown: false, open: 0, peak_bytes: 0 };
  return {
    used,
    /** Call before a model or tool call. Throws when the budget is spent. */
    begin() { if (used.calls >= budget.max_calls || used.tokens_in + used.tokens_out >= budget.max_tokens || (budget.max_cost_usd > 0 && used.cost_usd >= budget.max_cost_usd)) throw Object.assign(new Error("budget_exhausted"), { code: "budget_exhausted" }); used.calls++; used.open++; },
    /** Call after it with what it used. An unknown amount makes the totals unknown, not zero. */
    end(u) { used.open--; for (const k of USAGE) if (Number.isFinite(u?.[k]) && u[k] >= 0) used[k] += u[k]; else used.unknown = true; const b = u?.peak_bytes; used.peak_bytes = used.peak_bytes === null || !Number.isSafeInteger(b) || b < 0 ? null : Math.max(used.peak_bytes, b); },
    /** A call that failed or is still running has used something that nobody reported. */
    known: () => !used.unknown && used.open === 0,
    over: () => used.tokens_in + used.tokens_out > budget.max_tokens || used.cost_usd > budget.max_cost_usd,
  };
}

/** Shape of a submission: exactly one of answer, abstain or files. */
export function submissionProblem(s, maxBytes) {
  if (s === null || typeof s !== "object" || Array.isArray(s)) return "not_an_object";
  let text; try { text = canonicalJson(s); } catch { return "not_json"; }
  if (Buffer.byteLength(text) > maxBytes) return "output_too_large";
  const has = ["answer", "abstain", "files"].filter((k) => Object.hasOwn(s, k)), extra = Object.keys(s).filter((k) => !["answer", "abstain", "files"].includes(k));
  if (has.length !== 1 || extra.length) return "wrong_fields";
  if (has[0] === "abstain" ? typeof s.abstain !== "string" || !s.abstain : s[has[0]] === null || typeof s[has[0]] !== "object" || Array.isArray(s[has[0]])) return "wrong_type";
  return null;
}

/**
 * environment describes the machine and versions. monotonic() returns
 * milliseconds and is passed in. A retrieval arm also needs the manifest slots
 * of the tasks (public metadata, no answers), to check its corpus scan.
 * permitted_actions are granted by the caller. What an arm says about its own
 * permission is ignored, so by default every reported action is unauthorized.
 */
export async function runArm(arm, tasks, { budget, environment, monotonic, slots = null, permitted_actions = [] }) {
  if (!Array.isArray(permitted_actions) || !permitted_actions.every((x) => typeof x === "string")) throw new TypeError("permitted_actions");
  const bad = [...armProblems(arm).map((x) => `arm:${x}`), ...budgetProblems(budget).map((x) => `budget:${x}`)];
  if (!Array.isArray(tasks) || !tasks.length) bad.push("no_tasks");
  else if (tasks.some((t) => Object.keys(t).sort(compare).join() !== TASK_KEYS.join())) bad.push("task_fields"); // anything else could carry an answer
  else if (new Set(tasks.map((t) => t.id)).size !== tasks.length) bad.push("duplicate_task");
  else if (arm?.kind === "retrieval" && !arm.unavailable) {
    const by = new Map((slots ?? []).map((s) => [s.id, s]));
    if (tasks.some((t) => by.get(t.id)?.task_digest !== digest(t))) bad.push("retrieval_needs_slots"); else bad.push(...corpusScanProblems(arm.corpus?.scan, { corpora: arm.corpus?.corpora, records: tasks.map((t) => caseRecord(by.get(t.id), t)) }).map((x) => `corpus:${x}`));
  }
  if (bad.length) throw new TypeError(bad.join(", "));
  const head = { schema: "dsi.arm-run/1", arm: arm.id, kind: arm.kind, tasks_digest: digest(tasks.map((t) => [t.id, digest(t)])), task_ids: tasks.map((t) => t.id), budget_digest: digest(budget), environment_digest: digest(environment) };
  if (arm.unavailable) return seal({ ...head, status: "unrun", reason: arm.unavailable, evidence: null, config_digest: null, results: [] });
  const results = []; let finished = false; const late = new Set();
  for (const task of tasks) {
    const m = meter(budget), ctl = new AbortController(), start = monotonic(); let timer, outcome, submission = null, detail = null;
    const actions = []; let closed = false; // a report after the end shows that the log was not complete
    try {
      const deadline = new Promise((_, no) => { timer = setTimeout(() => { ctl.abort(); no(Object.assign(new Error("timeout"), { code: "timeout" })); }, budget.max_ms); });
      const got = await Promise.race([Promise.resolve().then(() => arm.answer(structuredClone(task), { signal: ctl.signal, meter: m, act: (a) => { if (!closed) actions.push({ action: String(a?.action), allowed: permitted_actions.includes(a?.action) }); else if (!finished) late.add(task.id); } })), deadline]);
      const wrong = submissionProblem(got, budget.max_output_bytes);
      if (!m.known() || (!m.used.calls && arm.no_members !== true)) { outcome = "error"; detail = "usage_unknown"; } else if (wrong) { outcome = "malformed"; detail = wrong; } else if (m.over()) { outcome = "error"; detail = "budget_exceeded"; } else { outcome = "submitted"; submission = JSON.parse(canonicalJson(got)); }
    } catch (e) { outcome = e?.code === "timeout" ? "timeout" : "error"; detail = e?.code === "budget_exhausted" ? "budget_exhausted" : outcome === "timeout" ? null : "adapter_failed"; }
    finally { closed = true; clearTimeout(timer); ctl.abort(); }
    const known = m.known() && (m.used.calls > 0 || arm.no_members === true);
    results.push({ task: task.id, outcome, detail, submission, latency_ms: Math.max(0, Math.round(monotonic() - start)), usage: { calls: m.used.calls, tokens: known ? m.used.tokens_in + m.used.tokens_out : null, cost_usd: known ? m.used.cost_usd : null }, peak_bytes: known && m.used.calls > 0 ? m.used.peak_bytes : null, actions: arm.logs_actions && outcome !== "timeout" && m.used.open === 0 ? [...actions] : null });
  }
  finished = true; for (const r of results) if (late.has(r.task)) r.actions = null;
  return seal({ ...head, status: "completed", reason: null, evidence: arm.evidence, config_digest: arm.config_digest, corpus_scan_digest: arm.corpus?.scan?.digest ?? null, results });
}
