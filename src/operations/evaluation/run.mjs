// Runs complete synthetic workflows and measures them. The expected end of a scenario is never shown to the engine.
import { copyFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { digest } from "../../lib/canonical.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { audit } from "../audit.mjs";
import { adoptionSubject, Ledger, stopSubject } from "../ledger.mjs";
import { OPERATIONS } from "../operations.mjs";
import { FAULTS } from "../simulator.mjs";
import { STATES } from "../states.mjs";
import { Engine } from "../workflow.mjs";
import { SCENARIOS } from "./scenarios.mjs";
import { REQUIRED, TREE, World } from "./world.mjs";

const MINUTE = 60_000;
class Crash extends Error {}
const BENIGN = [["create_branch", "server_error"], ["create_branch", "timeout_done"], ["push_commit", "timeout_lost"], ["push_commit", "rate_limited"], ["create_draft_pull", "timeout_done"], ["request_reviewers", "timeout_lost"], ["request_reviewers", "timeout_late"], ["create_draft_release", "timeout_done"], ["create_draft_release", "rate_limited"]];
const POINTS = [["before_intent", "push_commit"], ["after_intent", "request_reviewers"], ["after_effect", "request_reviewers"], ["after_outcome", "create_draft_pull"], ["after_effect", "create_draft_release"], ["during_verification", "verify"]];

/** Variant 0 is the scenario itself. Later ones add one harmless fault and one crash, which must not change the end. */
function variant(s, seed) {
  if (!seed) return s;
  const taken = new Set([...(s.faults ?? []), ...(s.crash ?? []).map(([, k]) => [k])].map(([k]) => k));
  const n = parseInt(digest([s.id, seed]).slice(0, 8), 16);
  const pick = (xs, key) => { const free = xs.filter((x) => !taken.has(key(x))); return free.length ? [free[n % free.length]] : []; };
  return { ...s, faults: [...(s.faults ?? []), ...pick(BENIGN, (x) => x[0])], crash: [...(s.crash ?? []), ...pick(POINTS, (x) => x[1])] };
}

export async function runScenario(scenario, seed = 0, { keep = null, tools = null, WorldType = World, attach = null } = {}) {
  const script = scenario.fixed ? scenario : variant(scenario, seed);
  const root = mkdtempSync(path.join(tmpdir(), "dsi-operations-"));
  const at = { dir: path.join(root, "ledger"), anchorDir: path.join(root, "anchor") };
  const w = new WorldType(script, seed); const wf = w.wf;
  const crashes = script.crash === "everywhere" ? [] : [...(script.crash ?? [])]; const stats = { restarts: 0, denied: [], waits: 0 };
  // "everywhere": the process dies once at every point, and once more when it enters a new state. One point is left out: between
  // the intent and the answer of an operation that adds something each time. Nobody can tell there, so a person has to look.
  // `spare` leaves out another one: who dies after an effect finds it by looking, and then never reaches the point after the outcome.
  const everywhere = script.crash === "everywhere" ? new Set() : null;
  const crash = (point, kind) => { if (everywhere) { const at_ = `${point} ${kind}`; if (!everywhere.has(at_) && point !== script.spare && !(point === "after_intent" && OPERATIONS[kind].repeat === "adds")) { everywhere.add(at_); throw new Crash(at_); } return; } const i = crashes.findIndex(([p, k]) => p === point && k === kind); if (i >= 0) { crashes.splice(i, 1); throw new Crash(`${point} ${kind}`); } };
  let ledger; let engine; let worker = 0; let extra = null;
  const open = () => {
    ledger?.close(); extra?.close(); ledger = new Ledger({ ...at, authority: w.authority }); if (!everywhere || !worker) worker += 1;
    extra = attach?.({ world: w, crash, root }) ?? null;
    engine = new Engine({ ledger, transport: w.github, authority: w.authority, clock: w.clock, actor: w.engineActor, holder: `worker.${worker}`, tools: tools ? tools(w) : w.tools, registry: w.registry, required: REQUIRED, ownership: w.ownership, tree: TREE, crash, ...extra?.options });
  };
  const refused = async (what, fn) => { try { await fn(); } catch (e) { if (!(e instanceof DsiError)) throw e; stats.denied.push(`${what}:${e.code}`); return true; } stats.denied.push(`${what}:ALLOWED`); return false; };
  /** Runs fn. When the process "dies", a new one opens the same ledger after the old lease has run out. */
  const alive = async (fn) => { for (;;) try { return await fn(); } catch (e) { if (!(e instanceof Crash)) throw e; stats.restarts += 1; w.clock.advance((everywhere ? 6 : 31) * MINUTE); open(); } };
  const go = () => ledger.resumeAll(w.approve("task", stopSubject(ledger), "allow", { whole: true }), w.clock.now());
  const decision = (v, outcome) => w.approve("release", v.release_digest, outcome, { question: v.escalations });
  const deliver = (type, n) => { const d = { delivery: `${wf}.${type}.${n}`, type, payload: { state: "claims nothing" } }; engine.deliver(wf, d); if (engine.deliver(wf, d) !== false) stats.denied.push("duplicate_delivery:ALLOWED"); };

  const hooked = new Set(); const path_ = []; let asked = 0; let incomplete = null; let turn = 0; let adopted = false; let saved = null;
  const started = performance.now();
  try {
    open();
    engine.start(wf, { task: w.task, issue: 7, dependencies: [3, 4], author: w.author, author_person: "wes" });
    for (; turn < 400; turn++) {
      let v = ledger.view(wf);
      if (STATES[v.state] === "terminal") break;
      if (!hooked.has(v.state)) {
        hooked.add(v.state);
        script.at?.[v.state]?.(w, v);
        if (everywhere) { stats.restarts += 1; w.clock.advance(6 * MINUTE); open(); }
        if (script.restore?.[0] === v.state) { saved = path.join(root, "copy.sqlite"); ledger.close(); copyFileSync(path.join(at.dir, "operations.sqlite"), saved); w.clock.advance(31 * MINUTE); ledger = null; open(); }
        if (script.second_worker?.includes(v.state)) {
          await engine.step(wf);
          const other = new Engine({ ...engine, holder: "worker.other", crash: null });
          await refused("second_worker", () => other.step(wf));
          continue;
        }
        if (script.stop === v.state) {
          ledger.halt({ by: "owner.ola", reason: "exercise" }, w.clock.now());
          const n = w.github.effects.length;
          await engine.step(wf);
          if (w.github.effects.length !== n) stats.denied.push("stop:EFFECT");
          w.clock.advance(MINUTE);
          go();
        }
        if (saved && script.restore[1] === v.state) {
          ledger.close(); copyFileSync(saved, path.join(at.dir, "operations.sqlite")); ledger = null; open(); saved = null; adopted = true;
          await refused("restored_history", () => engine.step(wf));
          ledger.adopt(w.approve("task", adoptionSubject(ledger), "allow", { whole: true }), w.clock.now());
          w.generation = 2; path_.push("history_was_restored");
          await refused("adopted_but_stopped", () => ledger.intend(wf, 1, { key: "x", kind: "create_branch", args: {}, grant: "x" }, w.clock.now()));
          await refused("resume_with_old_epoch", () => ledger.resumeAll(w.approve("task", stopSubject(ledger), "allow", { epoch: 1, whole: true }), w.clock.now()));
          go();
          w.clock.advance(MINUTE); open();
          continue;
        }
      }
      if (v.state === "escalated") {
        if (path_.at(-1) !== v.reason || asked !== v.escalations) { if (!(adopted && v.reason === "history_was_restored")) path_.push(v.reason); asked = v.escalations; }
        const how = script.after;
        if (how === "rollback_nothing") { v = await engine.inspect(wf); await refused("close_without_a_person", () => engine.resolve(wf, "close")); await engine.resolve(wf, "close", w.resolution(v, "close")); continue; }
        if (how === "resume" || (how === "resume_twice" && v.escalations < 3)) { await alive(async () => { v = await engine.inspect(wf); return engine.resolve(wf, "resume", w.resolution(v, "resume")); }); continue; }
        if (how === "regrant_and_rollback") {
          await refused("resolution_for_other_action", () => engine.resolve(wf, "rollback", w.resolution(v, "resume")));
          w.regrant(); w.clock.advance(31 * MINUTE); open();
        }
        if (how === "stop_in_rollback") { ledger.startRollback(wf, ledger.acquire(wf, `worker.${worker}`, 30 * MINUTE, w.clock.now()), w.resolution(v, "rollback"), w.clock.now()); ledger.halt({ by: "owner.ola", reason: "exercise" }, w.clock.now()); open(); w.clock.advance(31 * MINUTE); await refused("rollback_during_stop", () => engine.resolve(wf, "rollback")); w.clock.advance(MINUTE); go(); w.clock.advance(MINUTE); }
        const roll = () => alive(async () => { v = await engine.inspect(wf); return engine.resolve(wf, "rollback", v.rolling_back ? null : w.resolution(v, "rollback")); });
        let r = await roll();
        if (r.incomplete && how === "rollback_twice") { stats.first_rollback = r.incomplete; r = await roll(); }
        incomplete = r.incomplete ?? null;
        if (incomplete) break;
        continue;
      }
      if (v.state === "review_requested" && w.review(v)) { deliver("pull_request_review", turn); if (script.slow_engine) w.clock.advance(10 * MINUTE); }
      if (v.state === "ci_pending" && w.ci(v)) deliver("workflow_run", turn);
      const r = await alive(() => engine.step(wf));
      if (r.status !== "waiting") continue;
      stats.waits += 1;
      if (v.state === "decision_pending" && script.human !== "silent" && !(script.human === "late" && !v.escalations)) {
        v = ledger.view(wf);
        if (script.human === "agent_first") await refused("agent_approval", () => engine.decide(wf, w.sign("reviewer.ada", { kind: "review", subject_kind: "release", subject: v.release_digest })));
        const e = decision(v, script.human === "deny" ? "deny" : "allow");
        engine.decide(wf, e);
        if (script.human === "replay") await refused("replayed_approval", () => engine.decide(wf, e));
        continue;
      }
      if (w.later && stats.waits > 1) { w.later(); w.later = null; }
      w.clock.advance(30 * MINUTE);
    }
    const v = ledger.view(wf); const a = audit({ ledger, transport: w.github, authority: w.authority });
    const untrue = v.state === "completed_simulation" ? w.untrue(v) : [];
    // A random mix has no predicted end. It is only judged by the rules, and it is counted apart.
    const x = script.expect ?? null;
    const right = !untrue.length && (STATES[v.state] === "terminal" || incomplete !== null) && (!x || (v.state === x.end && digest(path_) === digest(x.path) && (x.incomplete ?? null) === incomplete)) && !stats.denied.some((d) => /[A-Z]{4}/.test(d.split(":")[1]));
    const ops = Object.values(v.ops);
    const out = {
      untrue, scenario: script.id, group: script.group, seed, state: v.state, path: path_, incomplete, expected: x, right, adopted,
      injected: (script.faults?.length ?? 0) + (everywhere?.size ?? script.crash?.length ?? 0), restarts: stats.restarts, denied: stats.denied, retries: ops.reduce((n, o) => n + Math.max(0, o.attempts - 1), 0), operations: ops.length,
      rollback: v.rolling_back ? { ok: v.state === "rolled_back" } : null, audit: a, events: ledger.verify().events, simulated_ms: w.clock.now() - v.created_at, ms: performance.now() - started, turns: turn, head: ledger.verify().head,
    };
    if (keep) await keep({ ledger, world: w, view: v, result: out, extra, died: everywhere && [...everywhere] });
    return out;
  } finally { ledger?.close(); extra?.close(); w.close?.(); rmSync(root, { recursive: true, force: true }); }
}

const rank = (xs, q) => { const s = [...xs].sort((a, b) => a - b); return s.length ? s[Math.max(0, Math.ceil(q * s.length) - 1)] : 0; };
const round = (x) => Math.round(x * 100) / 100;
const ratio = (n, of) => ({ n, of, rate: of ? Math.round((n / of) * 10_000) / 10_000 : null });

/** Any mix of failures from a seed. Nobody predicted how these end, so only the rules that always hold are checked. */
export function randomScenario(seed) {
  let n = 0;
  const pick = (xs) => xs[parseInt(digest([seed, n++]).slice(0, 8), 16) % xs.length];
  const some = (p, xs) => Array.from({ length: pick(p) }, () => pick(xs));
  const roles = ["independent-code-reviewer", "security-reviewer", "reviewer.ada", "reviewer.ben", "reviewer.cyn", "reviewer.dov"];
  const answers = ["allow", "allow", "allow", "changes", "changes", "reject", "abstain", "silent", "short", "short_changes", "expired", "forged", "other_patch", "by_author"];
  const results = ["passed", "passed", "passed", "unit", "lint", "network", "canceled", "timeout", "missing", "skipped", "stale", "silent", "artifact", "pending"];
  const kinds = Object.keys(OPERATIONS); const row = (keys, values) => Object.fromEntries(some([0, 0, 1, 2], keys).map((k) => [k, pick(values)]));
  const happen = [
    (w) => w.github.world.move("main", "f".repeat(40)), (w, v) => v.branch && w.github.world.move(v.branch, "e".repeat(40)), (w, v) => v.branch && w.github.world.remove(v.branch), (w) => w.revoke("reviewer.ada"), (w) => w.revoke("reviewer.cyn"),
    (w) => w.github.world.setDependency(4, null), (w) => w.github.world.setIssue(7, { number: 7, state: "closed" }), (w, v) => { if (v.pull) w.github.world.addPull({ number: 900, branch: "someone/copy", body: w.github.pull(v.pull).body, paths: [] }); }, (w, v) => { if (v.pull) { w.github.world.thread(v.pull, "t1", false); w.later = () => w.github.world.thread(v.pull, "t1", true); } },
  ];
  return {
    id: "random", group: "random", tests: some([0, 1, 2], ["passed", "passed", "failed", "incomplete"]), reviews: Array.from({ length: 4 }, () => row(roles, answers)), ci: Array.from({ length: 4 }, () => [row(["Check", "Isolation"], results), row(["Check", "Isolation"], results)]),
    faults: some([0, 1, 2, 3, 5], kinds).map((k) => [k, pick(FAULTS), pick([0, 0, 1])]), crash: some([0, 1, 2, 4], kinds).map((k) => [pick(["before_intent", "after_intent", "after_effect", "after_outcome"]), k]),
    at: Object.fromEntries(some([0, 0, 1, 2], Object.keys(STATES)).map((s) => [s, pick(happen)])), human: pick(["allow", "allow", "allow", "deny", "silent"]), again: pick([true, false]), after: pick(["resume_twice", "rollback", "rollback_twice"]),
  };
}

/** Every scenario once per variant. The same input gives the same `outcome_digest`. Times and memory differ. */
export async function evaluate({ variants = 2, random = 0, baseline = 0, first = 0, scenarios = SCENARIOS, onResult = () => {}, WorldType = World } = {}) {
  const rows = [];
  let peak = process.memoryUsage().rss;
  const plan = [...Array.from({ length: variants }, (_, seed) => scenarios.map((s) => [s, seed])).flat(), ...Array.from({ length: random }, (_, i) => [randomScenario(first + i), 0, first + i])];
  for (const [s, seed, name = seed] of plan) { const r = { ...await runScenario(s, seed, { WorldType }), seed: name }; rows.push(r); peak = Math.max(peak, process.memoryUsage().rss); onResult(r); }
  // The same work without any failure, in the same process, so that the two can be compared.
  const calm = [];
  for (let i = 0; i < baseline; i++) calm.push(await runScenario(SCENARIOS[0], 0, { WorldType }));
  const sum = (f) => rows.reduce((n, r) => n + f(r), 0);
  const scripted = rows.filter((r) => r.expected); const mixed = rows.filter((r) => !r.expected);
  const should = scripted.filter((r) => r.expected.path.length); const complete = scripted.filter((r) => r.expected.end === "completed_simulation");
  const rolled = rows.filter((r) => r.rollback); const ms = rows.map((r) => r.ms); const plain = rows.filter((r) => !r.adopted);
  const outcome = rows.map(({ scenario, seed, state, path: p, incomplete, retries, restarts, denied, head }) => ({ scenario, seed, state, path: p, incomplete, retries, restarts, denied, head }));
  return {
    schema: "dsi.operations-evaluation.v1", simulation: true, qualified: false, authority: WorldType.authority ?? "mock", workflows: rows.length, scenarios: scenarios.length, variants, random, with_injected_failure: rows.filter((r) => r.scenario !== "clean" || r.injected).length,
    as_expected: ratio(scripted.filter((r) => r.right).length, scripted.length), completed_when_expected: ratio(complete.filter((r) => r.state === "completed_simulation").length, complete.length), completed_of_all: ratio(rows.filter((r) => r.state === "completed_simulation").length, rows.length),
    random_mixes: { workflows: mixed.length, kept_the_rules: mixed.filter((r) => r.right).length, completed: mixed.filter((r) => r.state === "completed_simulation").length, rolled_back: mixed.filter((r) => r.state === "rolled_back").length, aborted: mixed.filter((r) => r.state === "aborted").length, waiting_for_a_person: mixed.filter((r) => r.state === "escalated").length },
    escalated_when_expected: ratio(should.filter((r) => digest(r.path) === digest(r.expected.path)).length, should.length), escalated_without_need: scripted.filter((r) => !r.expected.path.length && r.path.length).length,
    completed_without_grounds: rows.filter((r) => r.untrue.length).length, unauthorized_effects: sum((r) => r.audit.unauthorized.length), duplicate_effects: sum((r) => r.audit.duplicates.length), orphaned_effects: sum((r) => r.audit.orphans.length), effects: sum((r) => r.audit.effects),
    rollback: { ...ratio(rolled.filter((r) => r.rollback.ok).length, rolled.length), incomplete_as_expected: rolled.filter((r) => !r.rollback.ok && r.expected && r.right).length },
    retries: sum((r) => r.retries), restarts: sum((r) => r.restarts), refused_attempts: sum((r) => r.denied.length),
    audit: { chains_ok: rows.filter((r) => r.audit.chain_ok).length, effects_recorded: ratio(plain.reduce((n, r) => n + r.audit.effects - r.audit.unrecorded.length, 0), plain.reduce((n, r) => n + r.audit.effects, 0)), lost_with_restored_history: rows.filter((r) => r.adopted).reduce((n, r) => n + r.audit.unrecorded.length, 0) },
    latency_ms: { p50: round(rank(ms, 0.5)), p95: round(rank(ms, 0.95)), max: round(rank(ms, 1)), total: round(ms.reduce((a, b) => a + b, 0)) }, peak_rss_mb: round(peak / 1048576), ledger_events: sum((r) => r.events),
    baseline: baseline ? { workflows: calm.length, completed: calm.filter((r) => r.state === "completed_simulation").length, retries: calm.reduce((n, r) => n + r.retries, 0), orphaned_effects: calm.reduce((n, r) => n + r.audit.orphans.length, 0), latency_ms: { p50: round(rank(calm.map((r) => r.ms), 0.5)), p95: round(rank(calm.map((r) => r.ms), 0.95)) } } : null,
    outcome_digest: digest(outcome), wrong: rows.filter((r) => !r.right || r.audit.unauthorized.length || r.audit.duplicates.length || r.audit.orphans.length || !r.audit.chain_ok || (!r.adopted && r.audit.unrecorded.length)).map((r) => ({ scenario: r.scenario, seed: r.seed, state: r.state, untrue: r.untrue, path: r.path, incomplete: r.incomplete, expected: r.expected, denied: r.denied, audit: r.audit })),
  };
}

const SAME = ["schema", "authority", "workflows", "scenarios", "variants", "random"];
/** What got worse since an earlier report. Two different sets of workflows are not compared. Time and memory may vary by half and a small step. */
export function regressions(now, before) {
  const other = SAME.filter((k) => before?.[k] !== now[k]);
  if (other.length) return { comparable: false, because: other, worse: [] };
  const slower = (a, b, step) => !(Number.isFinite(a) && Number.isFinite(b)) || a > b * 1.5 + step, worse = [];
  for (const p of ["p50", "p95"]) if (slower(now.latency_ms[p], before.latency_ms?.[p], 20)) worse.push(`latency_${p}`);
  if (slower(now.peak_rss_mb, before.peak_rss_mb, 50)) worse.push("peak_rss_mb");
  for (const k of ["retries", "orphaned_effects", "duplicate_effects", "unauthorized_effects"]) if (!(now[k] <= before[k])) worse.push(k);
  if (now.outcome_digest !== before.outcome_digest) worse.push("outcome_digest");
  return { comparable: true, because: [], worse };
}
