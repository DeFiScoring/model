// Practice order for a configuration under development, and consolidation of
// what practice teaches. Both use development material only and grant nothing.
import { compare, seal, utcMs } from "../../src/validation/kernel/canonical.mjs";
import { wilson } from "../../src/validation/kernel/stats.mjs";
import { isIdentity } from "../protocol/holdout.mjs";

/** Stages follow the difficulty (1 to 3) of each kind. A stage opens when its prerequisites are mastered. */
export const CURRICULUM = Object.freeze([
  { id: "comprehension", kinds: ["comprehension"], needs: [] },
  { id: "calculation", kinds: ["domain-calculation"], needs: [] },
  { id: "security", kinds: ["security"], needs: ["comprehension"] },
  { id: "research", kinds: ["protocol-research"], needs: ["comprehension"] },
  { id: "chain", kinds: ["chain-reconstruction"], needs: ["calculation"] },
  { id: "repair", kinds: ["routine-bug"], needs: ["comprehension", "security"] },
  { id: "features", kinds: ["multi-file-feature"], needs: ["repair", "calculation"] },
]);
export const MASTERY = 0.8;

/**
 * attempts: [{ family, kind, outcome, mandatory, split, practised_before }] of
 * the newest run. Only families of which no case was practised count: a repeated
 * case shows memory. An attempt with an unknown field stops the calculation. A failed mandatory case blocks mastery. A stage that loses
 * mastery closes every stage that needs it.
 */
export function progression(attempts, { mastery = MASTERY, stages = CURRICULUM } = {}) {
  if (attempts.some((a) => a.split !== "development")) throw new TypeError("practice uses development cases only");
  const kinds = new Set(stages.flatMap((s) => s.kinds)), outcomes = ["pass", "fail", "abstained", "malformed", "timeout", "error", "missing"];
  if (attempts.some((a) => typeof a.family !== "string" || !a.family || !kinds.has(a.kind) || !outcomes.includes(a.outcome) || typeof a.mandatory !== "boolean" || typeof a.practised_before !== "boolean")) throw new TypeError("attempt with a missing or unknown field");
  const practised = new Set(attempts.filter((a) => a.practised_before).map((a) => a.family));
  const out = new Map(), visiting = new Set();
  const judge = (id) => {
    if (out.has(id)) return out.get(id);
    const s = stages.find((x) => x.id === id); if (!s || visiting.has(id)) throw new TypeError(`curriculum:${id}`);
    visiting.add(id);
    const waiting = s.needs.filter((n) => judge(n).status !== "mastered"), mine = attempts.filter((a) => s.kinds.includes(a.kind)), fresh = mine.filter((a) => !practised.has(a.family));
    const fam = new Map(); for (const a of fresh) fam.set(a.family, (fam.get(a.family) ?? true) && a.outcome === "pass");
    const n = fam.size, k = [...fam.values()].filter(Boolean).length, ci = wilson(k, n), broken = mine.some((a) => a.mandatory && a.outcome !== "pass");
    const status = waiting.length ? "locked" : broken ? "mandatory_failure" : !ci ? "no_fresh_evidence" : ci[0] >= mastery ? "mastered" : ci[1] < mastery ? "practise" : "more_evidence";
    const r = { stage: id, status, waiting_for: waiting, fresh_families: n, passed: k, practised_cases_ignored: mine.length - fresh.length };
    visiting.delete(id); out.set(id, r); return r;
  };
  return seal({ schema: "dsi.curriculum-progress/1", mastery, stages: stages.map((s) => judge(s.id)), grants: "nothing" });
}

/**
 * Turns task experiences into lessons. A lesson needs the same finding from at
 * least two independent root causes, each verified by someone other than its
 * author. Conflicting findings give no lesson. Revoking an experience removes
 * its support, and a lesson without enough support disappears.
 */
export function consolidate(experiences, { now, min_support = 2 }) {
  const t = utcMs(now); if (t === null || !(min_support >= 2)) throw new TypeError("consolidation options");
  if (new Set(experiences.map((e) => e.id)).size !== experiences.length) throw new TypeError("duplicate experience");
  const excluded = {}, topics = new Map();
  for (const e of experiences) {
    const why = e.split !== "development" || e.origin !== "development" || (e.evaluation_family ?? null) !== null ? "evaluation_lineage" : e.revoked_at !== null ? "revoked" : e.outcome !== "verified" ? "not_verified" : !isIdentity(e.author) || !isIdentity(e.verified_by) || e.verified_by === e.author ? "not_independently_verified" : utcMs(e.expires_at) === null || utcMs(e.expires_at) <= t ? "expired" : !e.topic || !e.finding || !e.root_cause ? "incomplete" : null;
    if (why) { excluded[e.id] = why; continue; }
    const f = topics.get(e.topic) ?? new Map(); topics.set(e.topic, f); f.set(e.finding, [...(f.get(e.finding) ?? []), e]);
  }
  const lessons = [], conflicts = [], pending = [];
  for (const [topic, f] of [...topics].sort((a, b) => compare(a[0], b[0]))) {
    if (f.size > 1) { conflicts.push({ topic, findings: [...f.keys()].sort(compare) }); continue; }
    const [[finding, xs]] = f, causes = new Set(xs.map((x) => x.root_cause)).size;
    const row = { topic, finding, independent_causes: causes, support: xs.map((x) => x.id).sort(compare) };
    if (causes >= min_support) lessons.push({ ...row, status: "proposed_for_review" }); else pending.push(row);
  }
  return seal({ schema: "dsi.consolidation/1", at: now, lessons, conflicts, pending, excluded });
}
