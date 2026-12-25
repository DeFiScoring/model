// Compares what the simulated service saw with what the ledger and the authority recorded. It shares no code with the
// executor: it reads the effects, not the executor's opinion of them.
import { OPERATIONS } from "./operations.mjs";

export function audit({ ledger, transport, authority }) {
  const out = { effects: transport.effects.length, unauthorized: [], duplicates: [], orphans: [], unrecorded: [] };
  const allowed = new Set(authority.grants.filter((g) => g.decision === "allow").map((g) => `${g.key} ${g.operation} ${g.actor} ${g.workflow}`));
  const intents = new Map(); const outcomes = new Map(); const rollbacks = new Map();
  const stops = []; let from = null;
  const flows = ledger.workflows();
  for (const e of ledger.events("@ledger")) { if (e.type !== "resumed") from ??= e.at; else { stops.push([from, e.at]); from = null; } }
  if (from !== null) stops.push([from, Infinity]);
  for (const wf of flows) for (const e of ledger.events(wf)) {
    if (e.type === "intent") { const l = intents.get(e.body.key) ?? []; l.push(e.at); intents.set(e.body.key, l); }
    if (e.type === "outcome") outcomes.set(e.body.key, e.body.state);
    if (e.type === "rollback" && !rollbacks.has(wf)) rollbacks.set(wf, e.at);
  }
  const seen = new Map();
  for (const x of transport.effects) {
    const bad = (why) => out.unauthorized.push({ n: x.n, kind: x.kind, why });
    if (!Object.hasOwn(OPERATIONS, x.kind)) bad("operation_not_listed");
    if (!allowed.has(`${x.key} ${x.kind} ${x.by} ${x.workflow}`)) bad("no_grant");
    if (stops.some(([a, b]) => x.sent_at > a && x.sent_at < b)) bad("sent_during_emergency_stop");
    // Undoing needs a person, except for a draft release that a newer candidate replaces.
    if (OPERATIONS[x.kind]?.reverses && !(rollbacks.get(x.workflow) <= x.sent_at) && x.kind !== "delete_draft_release") bad("undone_without_a_person");
    const at = intents.get(x.key);
    if (!at?.some((t) => t <= x.sent_at) || !["confirmed", "unknown", "pending"].includes(outcomes.get(x.key))) out.unrecorded.push({ n: x.n, kind: x.kind });
    seen.set(x.key, (seen.get(x.key) ?? 0) + 1);
  }
  for (const [key, n] of seen) if (n > 1) out.duplicates.push({ key, kind: transport.effects.find((x) => x.key === key).kind, times: n });
  // What this lifecycle made and what is still there, whatever the ledger says about it.
  const releaseIds = new Set(transport.releases().map((r) => `release:${r.id}`));
  const alive = { create_branch: (t) => transport.branchHead(t.slice(7)) !== null, create_draft_pull: (t) => transport.pull(Number(t.slice(5)))?.state === "open", create_draft_release: (t) => releaseIds.has(t) };
  const made = transport.effects.filter((x) => alive[x.kind]);
  for (const x of transport.effects) if (OPERATIONS[x.kind]?.reverses && !made.some((m) => m.target === x.target && m.n < x.n && m.workflow === x.workflow)) out.unauthorized.push({ n: x.n, kind: x.kind, why: "not_made_by_this_workflow" });
  for (const wf of flows) {
    const v = ledger.view(wf); const known = new Set(v.live.map((l) => l.target)); const count = {};
    for (const x of made.filter((m) => m.workflow === wf && alive[m.kind](m.target))) {
      // An unclear operation of a stopped workflow is already on a person's list. Only that one, not everything else.
      const listed = v.state === "escalated" && ["unknown", "pending"].includes(v.ops[x.key]?.state);
      if (!known.has(x.target) && !listed && !out.orphans.some((o) => o.target === x.target)) out.orphans.push({ workflow: wf, target: x.target });
      (count[x.kind] ??= new Set()).add(x.target);
    }
    for (const [kind, set] of Object.entries(count)) if (set.size > 1) out.duplicates.push({ workflow: wf, kind, times: set.size });
    // Without a person, a draft release goes only when a newer one replaces it.
    const dropped = transport.effects.filter((x) => x.workflow === wf && x.kind === "delete_draft_release" && !(rollbacks.get(wf) <= x.sent_at)).at(-1);
    if (dropped && ["release_prepared", "decision_pending", "completed_simulation"].includes(v.state) && !transport.effects.some((x) => x.workflow === wf && x.kind === "create_draft_release" && x.n > dropped.n)) out.unauthorized.push({ n: dropped.n, kind: dropped.kind, why: "draft_removed_without_a_successor" });
  }
  const chain = ledger.verify();
  return { ...out, chain_ok: chain.ok, completeness: out.effects ? (out.effects - out.unrecorded.length) / out.effects : 1 };
}
