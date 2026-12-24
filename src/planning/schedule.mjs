// Orders work items, finds conflicts and says what can run in parallel. It grants no lease and starts nothing.
// item: { id, title, deps: [id], write: [scope] | null, hours: [low, likely, high] | null, risk, work }. write null: not known yet.
import { inScope } from "../contracts/index.mjs";
import { compare, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { cycles, topological } from "./graph.mjs";

export const PLAN = "dsi.work-plan.v1";
/** Used when an item has no estimate. The range is wide on purpose, and the plan says so. */
export const NO_ESTIMATE = Object.freeze([4, 16, 60]);
const RISKS = ["low", "medium", "high"];
const round = (n) => Math.round(n * 100) / 100;
export const overlap = (a, b) => a.filter((x) => b.some((y) => x === y || inScope(x, [y]) || inScope(y, [x])));

/** Why two items cannot be written at the same time, or null. An unknown scope can touch anything. */
export function conflict(a, b) {
  if (a.write === null && b.write?.length !== 0 || b.write === null && a.write?.length !== 0) return { reason: "write_scope_unknown", paths: [] };
  if (!a.write || !b.write) return null;
  const paths = [...new Set([...overlap(a.write, b.write), ...overlap(b.write, a.write)])].sort(compare);
  return paths.length ? { reason: "same_files", paths } : null;
}
const writes = (x) => x.write === null || x.write.length > 0;

/** Earliest and latest times for one of the three estimates. Unlimited writers. */
function criticalPath(items, order, which) {
  const by = new Map(items.map((x) => [x.id, x])), start = new Map(), end = new Map(), users = new Map(items.map((x) => [x.id, []]));
  for (const id of order) { const x = by.get(id); start.set(id, Math.max(0, ...x.deps.map((d) => end.get(d)))); end.set(id, start.get(id) + x.hours[which]); for (const d of x.deps) users.get(d).push(id); }
  const total = Math.max(0, ...end.values()), late = new Map();
  for (const id of [...order].reverse()) late.set(id, Math.min(total, ...users.get(id).map((u) => late.get(u) - by.get(u).hours[which])));
  return { total, start, slack: new Map(order.map((id) => [id, late.get(id) - end.get(id)])), tail: new Map(order.map((id) => [id, total - (late.get(id) - by.get(id).hours[which])])) };
}

export function reviewsFor(item) {
  const need = [{ kind: "verification", rule: "not_an_author" }];
  if (item.risk === "high" || item.risk === "medium" && item.write === null) need.push({ kind: "security", rule: "not_an_author_and_not_the_verifier" });
  if (item.risk === "high") need.push({ kind: "human", rule: "decides_before_merge" });
  return need;
}

/**
 * @param options { max_writers, done: [id], external: Map(id -> "open" | "closed" | "unknown") for dependencies outside the list }
 */
export function schedule(list, { max_writers = 3, done = [], external = {}, context = {} } = {}) {
  if (!Number.isSafeInteger(max_writers) || max_writers < 1) fail("usage", "bad_max_writers");
  const ids = new Set(list.map((x) => x.id));
  if (ids.size !== list.length) fail("usage", "duplicate_item");
  for (const x of list) if (!RISKS.includes(x.risk) || (x.hours !== null && !(x.hours.length === 3 && x.hours.every((h) => Number.isFinite(h) && h >= 0) && x.hours[0] <= x.hours[1] && x.hours[1] <= x.hours[2]))) fail("usage", "bad_item");
  const finished = new Set(done), loops = cycles(list.map((x) => ({ id: x.id, deps: x.deps }))), outside = new Map(Object.entries(external).map(([k, v]) => [String(k), v]));
  const items = list.filter((x) => !finished.has(x.id)).map((x) => ({ ...x, estimated: x.hours !== null, hours: x.hours ?? [...NO_ESTIMATE], wait: x.deps.filter((d) => !ids.has(d) && !finished.has(d) && outside.get(String(d)) !== "closed"), deps: x.deps.filter((d) => ids.has(d) && !finished.has(d)) }));
  const { order, stuck } = topological(items);
  // Work that waits for something outside the list, or behind it, has no date.
  const held = new Set(stuck);
  const all = new Map(items.map((x) => [x.id, x])), given = new Map(list.map((x) => [x.id, x.deps]));
  for (const id of order) { const x = all.get(id); if (x.wait.length || x.deps.some((d) => held.has(d))) held.add(id); }
  const free = items.filter((x) => !held.has(x.id)), go = order.filter((id) => !held.has(id)), by = new Map(items.map((x) => [x.id, x]));
  const [low, likely, high] = [0, 1, 2].map((w) => criticalPath(free, go, w));

  // List scheduling: the longest remaining path first. Conflicting or surplus writers wait.
  const ended = new Map(), begun = new Map(), reasons = new Map(), left = new Set(go);
  let running = [], now = 0;
  while (left.size || running.length) {
    const ready = [...left].filter((id) => by.get(id).deps.every((d) => ended.has(d))).sort((a, b) => likely.tail.get(b) - likely.tail.get(a) || compare(String(a), String(b)));
    for (const id of ready) {
      const x = by.get(id), clash = running.map((r) => ({ with: r, ...(conflict(x, by.get(r)) ?? {}) })).find((c) => c.reason);
      if (clash) { if (!reasons.has(id)) reasons.set(id, { reason: clash.reason, with: clash.with, paths: clash.paths }); continue; }
      if (writes(x) && running.filter((r) => writes(by.get(r))).length >= max_writers) { if (!reasons.has(id)) reasons.set(id, { reason: "writer_limit", with: null, paths: [] }); continue; }
      begun.set(id, now); left.delete(id); running.push(id);
    }
    now = Math.min(...running.map((id) => begun.get(id) + by.get(id).hours[1]));
    for (const id of running) if (begun.get(id) + by.get(id).hours[1] <= now) ended.set(id, now);
    running = running.filter((id) => !ended.has(id));
  }
  const conflicts = [], looped = new Set(loops.flat());
  for (let i = 0; i < items.length; i++) for (const y of items.slice(i + 1)) { const c = conflict(items[i], y); if (c && c.reason === "same_files") conflicts.push({ a: items[i].id, b: y.id, ...c }); }
  const groups = Map.groupBy(go, (id) => begun.get(id));
  const plan = {
    schema: PLAN, context, max_writers, order: go, cycles: loops,
    critical_path: go.filter((id) => likely.slack.get(id) < 1e-9),
    hours: { path_low: round(low.total), path_likely: round(likely.total), path_high: round(high.total), work_low: round(free.reduce((n, x) => n + x.hours[0], 0)), work_likely: round(free.reduce((n, x) => n + x.hours[1], 0)), work_high: round(free.reduce((n, x) => n + x.hours[2], 0)), with_writer_limit_likely: round(Math.max(0, ...ended.values())), without_estimate: free.filter((x) => !x.estimated).length, validated: false },
    groups: [...groups].sort((a, b) => a[0] - b[0]).map(([start, g]) => ({ start: round(start), items: g })),
    items: items.map((x) => ({
      id: x.id, title: x.title, work: x.work ?? null, deps: given.get(x.id), write: x.write, hours: x.hours, estimated: x.estimated, risk: x.risk,
      readiness: looped.has(x.id) ? "in_a_cycle" : held.has(x.id) ? (x.wait.length ? "waits_for_other_work" : "behind_held_work") : x.deps.length ? "waits_in_this_plan" : "ready",
      waits_for: x.wait, slack_likely: held.has(x.id) ? null : round(likely.slack.get(x.id)), delayed_by: reasons.get(x.id) ?? null,
      worktree: writes(x) ? { name: `wt.${x.id}`, rule: x.write === null ? "no_lease_until_scope_is_known" : "one_writer_while_leased", scope: x.write } : null, reviews: reviewsFor(x),
    })),
    conflicts,
  };
  return { plan, digest: digest(plan) };
}

/** What is needed to continue later. It names the exact plan, so finished work is never credited to another one. */
export function checkpoint(planned, completed, { step, at }) {
  const ids = new Set(planned.plan.items.map((x) => x.id)), by = new Map(planned.plan.items.map((x) => [x.id, x]));
  for (const [id, receipt] of Object.entries(completed)) {
    if (!ids.has(id)) fail("usage", "item_not_in_plan");
    if (!/^[0-9a-f]{64}$/.test(receipt)) fail("usage", "receipt_digest_required");
    if (by.get(id).deps.some((d) => ids.has(d) && !Object.hasOwn(completed, d))) fail("drift", "completed_before_its_dependency");
  }
  const state = { plan: planned.digest, context: planned.plan.context, completed };
  return { schema: "dsi.plan-checkpoint.v1", ...state, checkpoint: { step, state_digest: digest(state), at } };
}
/** Reasons why a checkpoint cannot be continued. An empty list means it can. */
export function resumeProblems(saved, planned) {
  const { plan, context, completed } = saved, r = new Set();
  if (saved.checkpoint.state_digest !== digest({ plan, context, completed })) r.add("checkpoint_altered");
  if (plan !== planned.digest) r.add("plan_changed");
  for (const k of new Set([...Object.keys(context), ...Object.keys(planned.plan.context)])) if (context[k] !== planned.plan.context[k]) r.add(`${k}_changed`);
  return [...r].sort(compare);
}

/** Open issues as items. An issue has no estimate, so the plan reports only a wide range. */
export function backlogItems(snapshot) {
  const open = snapshot.issues.filter((x) => x.state === "open"), state = {};
  for (const x of snapshot.issues) if (x.state === "closed") state[x.number] = x.state_reason === "not_planned" ? "unknown" : "closed";
  for (const p of snapshot.pulls) state[p.number] ??= p.state === "merged" ? "closed" : "open";
  const items = open.map((x) => ({ id: x.number, title: x.title, deps: x.parsed.depends_on.map((d) => d.number), write: x.parsed.owned_paths.length ? x.parsed.owned_paths.map((p) => p.path) : null, hours: null, risk: { P0: "high", P1: "medium" }[x.parsed.priority] ?? "medium", work: null }));
  return { items, external: state };
}
