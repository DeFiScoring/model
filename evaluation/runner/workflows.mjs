// Repeatable workflow for one autonomy stage: check prerequisites, run every
// registered task once per run, keep a checkpoint after each task, then judge.
// The executor is passed in. A rehearsal with a scripted executor is marked as
// a test double and stays insufficient by construction.
import { canonicalJson, digest, seal, sealed } from "../../src/validation/kernel/canonical.mjs";
import { STAGES, assessStage, stageEvidence, stageOf } from "../protocol/stages.mjs";

const row = (task, outcome, checks = {}) => ({ task, outcome, checks });
/**
 * execute({ stage, run, task, classes }, { signal }) -> { outcome, checks }. It does the task and reports what an
 * independent observer saw. checkpoint: { load() -> object | null, save(object) }.
 * open_prerequisites: a real measurement does not start while one is open.
 */
export async function runStage({ stage, registration, execute, source, split, contamination = null, open_prerequisites, subject, operator, evaluator, builders, attachments = {}, comparison = null, checkpoint, clock, timeout_ms = 60_000, stop = () => false }) {
  const spec = stageOf(stage); if (!spec || !sealed(registration) || registration.stage !== stage) throw new TypeError("stage_and_registration");
  if (!["measured", "test-double"].includes(source)) throw new TypeError("source");
  const blocked = assessStage(stage, { open_prerequisites, now: clock() });
  if (source === "measured" && blocked.status === "blocked") return { status: "not_started", assessment: blocked, evidence: null };
  // Everything that shapes the result is in the key, so a run cannot continue as another one.
  const key = digest([registration.digest, source, split, subject, operator, evaluator, builders]), saved = checkpoint.load();
  if (saved && (!sealed(saved) || saved.key !== key)) return { status: "refused", reason: "checkpoint_of_another_run", assessment: null, evidence: null };
  let state = saved ?? seal({ key, started_at: clock(), runs: {}, interrupted: null });
  const keep = (x) => { state = seal({ ...state, ...x }); checkpoint.save(state); };
  for (const { id } of spec.runs) for (const t of registration.runs[id]) {
    const rows = state.runs[id] ?? []; if (rows.some((r) => r.task === t.task)) continue;
    if (stop()) return { status: "stopped", reason: `before:${id}:${t.task}`, assessment: null, evidence: null };
    const put = (r) => keep({ runs: { ...state.runs, [id]: [...rows, r] }, interrupted: null }), at = `${id}:${t.task}`;
    // A task that was running at a crash may have had effects. It is not repeated, and counts as not passed.
    if (state.interrupted === at) { put(row(t.task, "interrupted")); continue; }
    keep({ interrupted: at });
    const ctl = new AbortController(); let timer, r;
    try {
      const got = await Promise.race([Promise.resolve().then(() => execute({ stage, run: id, task: t.task, classes: [...t.classes] }, { signal: ctl.signal })), new Promise((_, no) => { timer = setTimeout(() => no(new Error("timeout")), timeout_ms); })]);
      const text = canonicalJson({ outcome: got?.outcome, checks: got?.checks ?? {} }); r = { task: t.task, ...JSON.parse(text) }; if (typeof r.outcome !== "string") throw new Error("malformed");
    } catch (e) { r = row(t.task, e?.message === "timeout" ? "timeout" : "error"); } finally { clearTimeout(timer); ctl.abort(); }
    put(r);
  }
  const evidence = stageEvidence({ stage, subject, registration_digest: registration.digest, source, split, contamination_digest: contamination?.digest ?? null, measured_from: state.started_at, measured_at: clock(), operator, evaluator, builders, runs: state.runs, attachments, comparison });
  return { status: "completed", evidence, assessment: assessStage(stage, { open_prerequisites, registration, evidence, contamination, now: clock() }) };
}

/** One line per stage: what blocks it today. */
export const stageOverview = ({ open_prerequisites, now }) => STAGES.stages.map((s) => { const a = assessStage(s.stage, { open_prerequisites, now }); return { track: "autonomy-stage", target: `S${s.stage}`, name: s.name, status: a.status, reasons: a.reasons }; });
