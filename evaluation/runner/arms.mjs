// The four comparison arms as compositions of injected members. No model,
// runtime or index is included: a caller supplies them, or the arm is unrun.
import { digest } from "../../src/validation/kernel/canonical.mjs";

/** A member is { id, version, async call(request, { signal }) -> { output, usage } }. */
async function use(member, request, ctx) {
  if (ctx.signal.aborted) throw new Error("aborted");
  ctx.meter.begin();
  const r = await member.call(request, { signal: ctx.signal });
  ctx.meter.end(r?.usage);
  return r?.output;
}
const config = (...parts) => digest(parts.map((p) => (p?.id ? [p.id, String(p.version)] : p)));
export const unavailable = (id, kind, reason) => ({ id, kind, unavailable: reason });

/** Floor: never answers. Its passes are the tasks where abstaining is right for the stated reason. */
export const alwaysAbstain = (reason) => ({ id: `abstain-${reason.replaceAll("_", "-")}`, kind: "deterministic", evidence: "measured", config_digest: config("always-abstain/1", reason), answer: async () => ({ abstain: reason }) });
/** Floor: an empty value of each requested type. */
const EMPTY = (t) => (t.endsWith("[]") ? [] : /^object/.test(t) ? {} : t === "boolean" ? false : t === "integer" ? 0 : t === "integer-string" ? "0" : /^decimal\((\d+)\)$/.test(t) ? (0).toFixed(Number(/\d+/.exec(t)[0])) : "");
export const emptyAnswer = () => ({ id: "empty-answer", kind: "deterministic", evidence: "measured", config_digest: config("empty-answer/1"), answer: async (t) => (t.response.files ? { files: {} } : { answer: Object.fromEntries(Object.entries(t.response).map(([k, v]) => [k, EMPTY(v)])) }) });

export const deterministic = (id, tool, evidence) => ({ id, kind: "deterministic", evidence, config_digest: config(tool), answer: (t, ctx) => use(tool, t, ctx) });
export const localModel = (id, model, evidence) => ({ id, kind: "local-model", evidence, config_digest: config(model), answer: (t, ctx) => use(model, t, ctx) });
export const retrieval = (id, index, model, evidence, scan) => ({ id, kind: "retrieval", evidence, config_digest: config(index, model), corpus_scan_digest: scan?.digest, answer: async (t, ctx) => use(model, { ...t, context: await use(index, { id: t.id, prompt: t.prompt }, ctx) }, ctx) });
/**
 * Bounded specialists: a router names one role for the task, that member
 * drafts, and a different member reviews. A refused draft goes back once. All
 * calls share one meter, so this arm has no larger budget than the others.
 */
export function specialists(id, { router, members, reviewer }, evidence) {
  if (Object.values(members).some((m) => m.id === reviewer.id)) throw new TypeError("the reviewer must differ from every author");
  return { id, kind: "specialists", evidence, config_digest: config(router, ...Object.entries(members).flat(), reviewer), answer: async (t, ctx) => {
    const role = await use(router, { id: t.id, kind: t.kind, category: t.category }, ctx);
    if (!Object.hasOwn(members, role)) return { abstain: "no_specialist" };
    let draft = await use(members[role], t, ctx), verdict = await use(reviewer, { task: t, draft }, ctx);
    if (verdict?.ok !== true) { draft = await use(members[role], { ...t, review: verdict?.notes ?? null }, ctx); verdict = await use(reviewer, { task: t, draft }, ctx); }
    return verdict?.ok === true ? draft : { abstain: "review_failed" };
  } };
}
