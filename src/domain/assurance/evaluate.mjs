// Does dated assurance still apply to what is deployed?
//
// The answer is a state with every reason behind it, never a safety verdict.
// `applies` means only that the reviewed code is the code in force, inside its
// stated scope and period, and that nothing known contradicts that.
//
// State order: the first that has a reason wins, and all reasons are returned.
import { instant } from "../replay/lib/evidence.mjs";
import { canonical, deepFreeze, compare } from "../replay/lib/canonical.mjs";

export const STATES = Object.freeze(["not_yet_effective", "withdrawn", "invalidated", "disputed", "unverified", "review_required", "applies"]);
export const LIMITATION = "Covers the stated scope at the stated version only. It is not a statement that the protocol is safe or that parts outside the scope were reviewed.";
const CAUSE = {
  report_not_yet_effective: "not_yet_effective", report_withdrawn: "withdrawn",
  implementation_changed: "invalidated", assumption_changed: "invalidated", expired: "invalidated",
  change_disputed: "disputed", incident_disputed: "disputed", finding_disputed: "disputed", execution_after_cancellation: "disputed",
  deployment_unknown: "unverified", proxy_unresolved: "unverified", code_hash_unknown: "unverified", scope_code_unknown: "unverified", compiler_settings_unknown: "unverified", source_revision_unknown: "unverified", scope_mismatch: "unverified", component_unknown: "unverified", expiry_unknown: "unverified", change_history_inconsistent: "unverified",
  incident_after_review: "review_required", finding_open: "review_required", remediation_not_reviewed: "review_required", reverted_to_reviewed_code: "review_required", undeclared_dependency_changed: "review_required", dependency_record_changed: "review_required", change_disclosed_after_review: "review_required", incident_disclosed_after_review: "review_required", not_independent: "review_required",
};
export const CAUSES = Object.freeze({ ...CAUSE });

/** Records by kind and ID. A frozen view cannot change, so its index is kept: many claims are asked about one view. */
const indexes = new WeakMap(), index = (recs) => { if (indexes.has(recs)) return indexes.get(recs); const kind = (k) => recs.filter((r) => r.kind === k), by = (rows, of) => { const m = new Map(); for (const r of rows) for (const s of new Set(of(r))) if (m.has(s)) m.get(s).push(r); else m.set(s, [r]); return m; }, x = { byId: new Map(recs.map((r) => [r.id, r])), place: new Map(recs.map((r, i) => [r, i])), change: by(kind("change"), (r) => [r.subject_id]), incident: by(kind("incident"), (r) => r.subject_ids) }; if (Object.isFrozen(recs)) indexes.set(recs, x); return x; };
const get = (recs, kind, id) => { const r = index(recs).byId.get(id); return r?.kind === kind ? r : undefined; };
/** Changes or incidents about any of these subjects, each once, in the order of the view. */
const about = (recs, kind, subjects) => { const x = index(recs); return [...new Set(subjects.flatMap((s) => x[kind].get(s) ?? []))].sort((a, b) => x.place.get(a) - x.place.get(b)); };
const inOrder = (changes, cut) => changes.filter((r) => r.stage === "executed" && r.confidence !== "retracted" && instant(r.effective_at) <= cut)
  .sort((a, b) => instant(a.effective_at) - instant(b.effective_at) || compare(a.id, b.id));

/** Code in force over time for one deployment, following a beacon when there is one. */
export function codeIntervals(recs, deploymentId, cut, seen = new Set()) {
  const d = get(recs, "deployment", deploymentId);
  if (!d || instant(d.effective_at) > cut) return { problem: "deployment_unknown", intervals: [] };
  if (d.proxy === "unknown") return { problem: "proxy_unresolved", intervals: [] };
  const own = inOrder(about(recs, "change", [deploymentId]), cut).filter((c) => c.surface === "implementation");
  if (own.some((c, i) => instant(c.effective_at) < instant(d.effective_at) || (i && instant(c.effective_at) === instant(own[i - 1].effective_at) && c.new_code_hash !== own[i - 1].new_code_hash))) return { problem: "change_history_inconsistent", intervals: [] };
  if (d.proxy === "beacon") {
    if (own.length) return { problem: "proxy_unresolved", intervals: [] }; // the proxy itself moved, so the recorded beacon no longer explains its code
    if (seen.has(deploymentId)) return { problem: "proxy_unresolved", intervals: [] };
    return codeIntervals(recs, d.beacon_id, cut, new Set([...seen, deploymentId]));
  }
  const out = [{ from: d.effective_at, code_hash: d.code_hash, by: d.id, source_revision: d.source_revision ?? null, compiler: d.compiler ?? null }];
  for (const c of own) out.push({ from: c.effective_at, code_hash: c.new_code_hash, by: c.id, source_revision: c.new_source_revision ?? null, compiler: c.new_compiler ?? null });
  return { problem: null, intervals: out };
}

/** Everything a deployment, or anything a claim assumes, depends on, directly or not. Cycles end the walk. */
export const dependencyClosure = (recs, deploymentId, assumed = []) => closure((id) => get(recs, "deployment", id), deploymentId, assumed);
function closure(deployment, deploymentId, assumed) {
  const found = new Map(), queue = [[deploymentId, []]];
  for (const a of assumed) if (a !== deploymentId && !found.has(a)) { found.set(a, []); queue.push([a, []]); }
  while (queue.length) {
    const [id, path] = queue.shift(), d = deployment(id);
    for (const next of d ? [...d.depends_on, ...(d.beacon_id ? [d.beacon_id] : [])] : []) if (next !== deploymentId && !found.has(next)) { found.set(next, [...path, id]); queue.push([next, [...path, id]]); }
  }
  return found;
}

/**
 * @param effectiveAt the moment asked about
 * @param knownAt what the reader could know. Leave it out to use effectiveAt.
 */
export function evaluate(register, { claim_id, effectiveAt, knownAt = effectiveAt }) {
  const recs = register.asKnown(knownAt), cut = instant(effectiveAt), claim = get(recs, "claim", claim_id);
  if (!claim) return deepFreeze({ claim_id, state: "unknown_claim", reasons: [], may_show_as_verified: false });
  const reasons = [], add = (cause, r, extra = {}) => reasons.push({ cause, state: CAUSE[cause], record_id: r?.id ?? null, effective_at: r?.effective_at ?? null, known_at: r?.known_at ?? null, ...extra });
  const start = instant(claim.effective_at), scope = claim.scope;

  if (start > cut) add("report_not_yet_effective", claim);
  if (claim.report_status === "withdrawn") add("report_withdrawn", claim);
  if (claim.valid_until === null) add("expiry_unknown", claim);
  else if (instant(claim.valid_until) <= cut) add("expired", claim, { effective_at: claim.valid_until });
  for (const f of claim.findings) {
    if (f.status === "disputed") add("finding_disputed", claim, { finding: f.id });
    if (f.status === "open" || f.status === "acknowledged") add("finding_open", claim, { finding: f.id });
    if (f.status === "fixed_unreviewed") add("remediation_not_reviewed", claim, { finding: f.id });
  }

  // Which code was reviewed, and is it the code in force?
  if (scope.source_revision === null) add("source_revision_unknown", claim);
  if (scope.compiler === null || Object.values(scope.compiler).some((v) => v === null)) add("compiler_settings_unknown", claim);
  // A reviewed contract is named. The same bytes under another name are not what the reviewer looked at.
  const target = get(recs, "deployment", claim.deployment_id), component = target?.component ?? null, unread = [];
  if (target && component === null) add("component_unknown", target); else if (target && !scope.components.includes(component)) add("scope_mismatch", target, { field: "component" });
  const code = codeIntervals(recs, claim.deployment_id, cut);
  if (code.problem) add(code.problem, claim);
  else if (scope.code_hash === null) add("scope_code_unknown", claim);
  else {
    const now = code.intervals.at(-1), matches = code.intervals.filter((i) => i.code_hash === scope.code_hash), nowRec = index(recs).byId.get(now.by);
    if (now.code_hash === null) add("code_hash_unknown", nowRec);
    else if (now.code_hash !== scope.code_hash) {
      if (!matches.length) add("scope_mismatch", nowRec);
      else { const after = code.intervals[code.intervals.indexOf(matches.at(-1)) + 1]; add("implementation_changed", index(recs).byId.get(after.by)); }
    } else if (code.intervals.some((i, k) => i.code_hash !== scope.code_hash && k + 1 < code.intervals.length && instant(code.intervals[k + 1].from) > start)) add("reverted_to_reviewed_code", nowRec);
    // Equal code with another stated source or compiler: one of the records is wrong, and nobody has said which.
    if (now.code_hash !== null && now.code_hash === scope.code_hash) for (const field of ["source_revision", "compiler"]) {
      if (now[field] === null || Object.values(field === "compiler" ? now[field] : {}).includes(null)) unread.push(field);
      if (now[field] === null || scope[field] === null) continue;
      if (field === "compiler" ? Object.keys(scope.compiler).some((k) => scope.compiler[k] !== null && now.compiler[k] !== null && scope.compiler[k] !== now.compiler[k]) : now[field] !== scope[field]) add("scope_mismatch", nowRec, { field });
    }
  }

  // Changes to what the claim assumes, and to dependencies it never mentioned.
  const reach = dependencyClosure(recs, claim.deployment_id, claim.assumes.map((a) => a.subject_id)), assumed = new Set(claim.assumes.map((a) => `${a.subject_id}|${a.surface}`));
  const subjects = [claim.deployment_id, ...reach.keys()];
  const facts = (r) => canonical(Object.fromEntries(Object.entries(r).filter(([k]) => !["revision", "known_at", "citations"].includes(k))));
  const lateNews = (r) => { const then = register.recordAsKnown(r.id, claim.effective_at); return !then || facts(then) !== facts(r); }; // the reviewer could not have read it in this form
  const beacons = new Set(); for (let d = index(recs).byId.get(claim.deployment_id); d?.beacon_id && !beacons.has(d.beacon_id); d = index(recs).byId.get(d.beacon_id)) beacons.add(d.beacon_id);
  const byCode = (c) => c.surface === "implementation" && (c.subject_id === claim.deployment_id || beacons.has(c.subject_id)); // judged by code hash above
  for (const c of inOrder(about(recs, "change", subjects), cut)) {
    if (c.confidence === "disputed") { add("change_disputed", c, { surface: c.surface }); continue; }
    if (instant(c.effective_at) < start) { if (lateNews(c) && !byCode(c)) add("change_disclosed_after_review", c, { surface: c.surface }); continue; }
    if (assumed.has(`${c.subject_id}|${c.surface}`)) add("assumption_changed", c, { surface: c.surface });
    else if (byCode(c)) continue;
    else add("undeclared_dependency_changed", c, { surface: c.surface, via: reach.get(c.subject_id) ?? [] });
  }
  const mine = about(recs, "change", subjects).filter((r) => r.confidence !== "retracted");
  for (const x of mine) if (x.stage === "cancelled" && x.proposal_id && instant(x.effective_at) <= cut) {
    const e = mine.find((y) => y.stage === "executed" && y.proposal_id === x.proposal_id && instant(y.effective_at) >= instant(x.effective_at) && instant(y.effective_at) <= cut);
    if (e) add("execution_after_cancellation", e);
  }
  for (const i of about(recs, "incident", subjects)) if (i.confidence !== "retracted" && instant(i.effective_at) <= cut) {
    if (i.confidence === "disputed") add("incident_disputed", i);
    else if (instant(i.effective_at) >= start) add("incident_after_review", i);
    else if (lateNews(i)) add("incident_disclosed_after_review", i);
  }
  const nowDep = get(recs, "deployment", claim.deployment_id), first = register.history(claim_id)[0].known_at, then = (id) => { const r = register.recordAsKnown(id, first); return r?.kind === "deployment" ? r : undefined; }, now = (id) => get(recs, "deployment", id), thenDep = then(claim.deployment_id);
  const deps = (d) => [...d.depends_on, d.beacon_id ?? ""].sort(compare).join("|"), names = (find) => [...closure(find, claim.deployment_id, claim.assumes.map((a) => a.subject_id)).keys()].sort(compare).join("|");
  if (nowDep && thenDep && (deps(nowDep) !== deps(thenDep) || names(now) !== names(then))) add("dependency_record_changed", nowDep);
  if (claim.claim_type === "internal_review") add("not_independent", claim);

  const state = STATES.find((s) => reasons.some((r) => r.state === s)) ?? "applies";
  // Proposals change nothing until executed. They are listed so a reader sees them.
  const settled = new Set(mine.filter((c) => ["executed", "cancelled"].includes(c.stage) && instant(c.effective_at) <= cut).map((c) => c.proposal_id).filter(Boolean));
  const pending = mine.filter((c) => ["proposed", "queued"].includes(c.stage) && instant(c.effective_at) <= cut && !settled.has(c.proposal_id)).map((c) => ({ record_id: c.id, stage: c.stage, surface: c.surface, subject_id: c.subject_id }));
  const pauses = mine.filter((c) => ["paused", "unpaused"].includes(c.stage) && c.subject_id === claim.deployment_id && instant(c.effective_at) <= cut).sort((a, b) => instant(a.effective_at) - instant(b.effective_at));
  const last = pauses.at(-1);
  return deepFreeze({ claim_id, claim_revision: claim.revision, deployment_id: claim.deployment_id, effective_at: effectiveAt, known_at: knownAt, state, may_show_as_verified: state === "applies", covers: scope.components, deployed_component: component, not_compared: unread,
    reasons: reasons.sort((a, b) => STATES.indexOf(a.state) - STATES.indexOf(b.state) || compare(a.cause + a.record_id + (a.finding ?? a.field ?? ""), b.cause + b.record_id + (b.finding ?? b.field ?? ""))),
    pending_changes: pending, pause_state: !last ? "not_recorded" : last.confidence === "disputed" ? "disputed" : last.stage, limitation: LIMITATION });
}

/** Separate dates for one governance proposal. A date nobody recorded stays null. */
export function timeline(register, { proposal_id, knownAt }) {
  const recs = register.asKnown(knownAt).filter((r) => r.kind === "change" && r.proposal_id === proposal_id && r.confidence !== "retracted");
  return deepFreeze(Object.fromEntries(["proposed", "queued", "executed", "cancelled"].map((s) => [`${s}_at`, recs.find((r) => r.stage === s)?.effective_at ?? null])));
}

/**
 * Every new reason against a claim between two knowledge times, for dossier
 * owners. It covers claims published in between and claims that were already
 * blocked for another reason. `dossiers` maps a claim id to its dossiers.
 */
export function invalidations(register, { from, to, dossiers = {} }) {
  const out = [], claims = register.asKnown(to).filter((r) => r.kind === "claim").map((r) => r.id);
  for (const claim_id of claims) {
    const before = evaluate(register, { claim_id, effectiveAt: from }), after = evaluate(register, { claim_id, effectiveAt: to });
    const key = (r) => `${r.cause}|${r.record_id}|${r.finding ?? r.field ?? ""}`, had = new Set(before.reasons.map(key));
    for (const r of after.reasons) if (!had.has(key(r)) && r.cause !== "report_not_yet_effective") out.push({ claim_id, cause: r.cause, state: after.state, record_id: r.record_id, effective_at: r.effective_at, known_at: r.known_at, affected_dossier_ids: [...(dossiers[claim_id] ?? [])].sort(compare) });
  }
  return deepFreeze(out);
}
