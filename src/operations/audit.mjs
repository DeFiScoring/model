// Compares what the simulated service saw with what the ledger and the authority recorded. It shares no code with the
// executor: it reads the effects, not the executor's opinion of them.
import { OPERATIONS } from "./operations.mjs";

export function audit({ ledger, transport, authority }) {
  const out = { effects: transport.effects.length, unauthorized: [], duplicates: [], orphans: [], unrecorded: [] };
  const allowed = new Set(authority.grants.filter((g) => g.decision === "allow").map((g) => `${g.key} ${g.operation} ${g.actor} ${g.workflow}`));
  const intents = new Map(); const outcomes = new Map(); const rollbacks = new Map(); const releases = new Map();
  const stops = []; let from = null;
  const flows = ledger.workflows();
  for (const e of ledger.events("@ledger")) { if (e.type !== "resumed") from ??= e.at; else { stops.push([from, e.at]); from = null; } }
  if (from !== null) stops.push([from, Infinity]);
  for (const wf of flows) for (const e of ledger.events(wf)) {
    if (e.type === "intent") { const l = intents.get(e.body.key) ?? []; l.push(e.at); intents.set(e.body.key, l); }
    if (e.type === "outcome") outcomes.set(e.body.key, e.body.state);
    if (e.type === "rollback" && !rollbacks.has(wf)) rollbacks.set(wf, e.at);
    if (e.type === "intent" && e.body.kind === "create_draft_release") releases.set(wf, (releases.get(wf) ?? 0) + 1);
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
    if (!at?.some((t) => t <= x.sent_at) || !["confirmed", "unknown", "absent"].includes(outcomes.get(x.key))) out.unrecorded.push({ n: x.n, kind: x.kind });
    seen.set(x.key, (seen.get(x.key) ?? 0) + 1);
  }
  for (const [key, n] of seen) if (n > 1) out.duplicates.push({ key, kind: transport.effects.find((x) => x.key === key).kind, times: n });
  for (const wf of flows) {
    const v = ledger.view(wf); const r = transport.traces(wf, `dsi/${wf.slice(3)}/`);
    const known = new Set(v.live.map((l) => l.target));
    // An unclear operation of a stopped workflow is already on a person's list.
    const listed = v.state === "escalated" && Object.values(v.ops).some((o) => o.state === "unknown" || o.state === "pending");
    for (const t of [...r.branches.map((b) => `branch:${b}`), ...r.pulls.map((p) => `pull:${p}`), ...r.releases.map((x) => `release:${x}`)]) if (!known.has(t) && !listed) out.orphans.push({ workflow: wf, target: t });
    for (const [what, n] of [["draft_release", r.releases.length], ["pull_request", r.pulls.length], ["branch", r.branches.length]]) if (n > 1) out.duplicates.push({ workflow: wf, kind: what, times: n });
  }
  const chain = ledger.verify();
  return { ...out, chain_ok: chain.ok, completeness: out.effects ? (out.effects - out.unrecorded.length) / out.effects : 1 };
}
