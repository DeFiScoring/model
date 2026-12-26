import test from "node:test";
import assert from "node:assert/strict";
import { createLedger, corroborate, traceLineage, itemProblem } from "../../../src/domain/replay/ledger.mjs";
import { cachePut, cacheGet } from "../../../src/domain/replay/cache.mjs";
import { crawl, smallestFailure, FAULTS } from "../../../src/domain/replay/faults.mjs";
import { digest } from "../../../src/domain/replay/lib/canonical.mjs";
import { forAll, prng } from "../../../src/domain/replay/lib/prng.mjs";

const T = (min, s = 0) => new Date(Date.UTC(2026, 0, 1, 0, min, s)).toISOString().replace(".000", "");
const raw = (x) => digest({ raw: x });
const item = (o = {}) => { const b = { source_id: "s1", partition: "p1", subject_id: "x", event_id: "e1", observed_at: T(0), source_revision: 1, status: "observed", value: "10", licence: "ok", owner: "synthetic", upstream_group: "g1", ...o }; return { raw_digest: raw([b.source_id, b.subject_id, b.event_id, b.source_revision, b.value]), ...b }; };
const fail = (o) => item({ status: "unavailable", value: null, reason: "provider_timeout", ...o });
const mk = () => createLedger({ maxAgeSeconds: 600, allowedLicences: ["ok"] });
let n = 0; const put = (l, min, ...items) => l.deliver({ attempt_id: `t${n++}`, known_at: T(min), items });
const read = (l, min, o = {}) => l.read({ source_id: "s1", partition: "p1", subject_id: "x", asOf: T(min), ...o });

test("as-of reads never see a later correction, and the original stays in history", () => {
  const l = mk(); put(l, 1, item()); assert.equal(put(l, 5, item({ source_revision: 2, value: "12" })).counts.revision, 1);
  assert.equal(read(l, 0).status, "missing"); assert.equal(read(l, 1).value, "10"); assert.equal(read(l, 4).value, "10"); assert.equal(read(l, 5).value, "12"); assert.equal(l.counts().rows, 2);
});
test("an older restatement that arrives late does not replace the newer one", () => {
  const l = mk(); put(l, 1, item()); put(l, 2, item({ source_revision: 3, value: "13" })); assert.equal(put(l, 3, item({ source_revision: 2, value: "12" })).counts.late_revision, 1);
  assert.equal(read(l, 3).value, "13");
});
test("duplicates, attempt replay, attempt reuse and conflicting revisions", () => {
  const l = mk(), a = { attempt_id: "A", known_at: T(1), items: [item()] };
  assert.equal(l.deliver(a).result, "applied"); assert.equal(l.deliver(a).result, "replayed"); assert.deepEqual(l.deliver({ ...a, items: [item({ value: "11" })] }), { result: "refused", reason: "attempt_id_reused" });
  assert.equal(put(l, 2, item(), item()).counts.duplicate, 2); assert.equal(l.counts().rows, 1);
  assert.equal(put(l, 3, item({ value: "99" })).result, "failed"); assert.equal(l.dead()[0].reason, "conflicting_revision"); assert.equal(read(l, 3).value, "10");
  assert.throws(() => put(l, 1, item({ event_id: "z" })), /known_at_went_backwards/);
});
test("a delivery that stops after any write leaves nothing behind, and the same delivery then succeeds", () => {
  const items = [item(), item({ source_revision: 2, value: "12" }), item({ event_id: "e2" }), item({ source_id: "" })], m = { attempt_id: "one", known_at: T(1), items, checkpoint: { stream: "s", cursor: { page: 1 } } }, whole = mk(); whole.deliver(m);
  for (let i = 0; i < 6; i++) { const l = mk(), empty = mk().economicDigest(); assert.throws(() => l.deliver({ ...m, interruptAfter: i }), /injected/, `${i}`); assert.deepEqual([l.economicDigest(), l.counts(), l.dead(), l.checkpoint("s")], [empty, mk().counts(), [], null]); assert.equal(l.deliver(m).result, "partial"); assert.equal(l.economicDigest(), whole.economicDigest()); assert.deepEqual(l.counts(), { rows: 3, dead: 1, retractions: 0 }); assert.equal(put(l, 1, item({ source_revision: 2, value: "12" })).counts.duplicate, 1); }
  assert.doesNotThrow(() => mk().deliver({ ...m, interruptAfter: 6 }), "four items, the attempt and the checkpoint are six writes");
});
test("changing what was delivered, or what came back, does not change the ledger", () => {
  const ref = { network: "n", hash: "h1" }, cursor = { page: 1 }, l = mk(), m = { attempt_id: "one", known_at: T(1), items: [item({ chain_ref: ref })], checkpoint: { stream: "s", cursor } }, out = l.deliver(m), before = l.economicDigest();
  ref.hash = "h2"; cursor.page = 9; out.counts.new = 7; assert.deepEqual(l.checkpoint("s"), { page: 1 }); assert.equal(l.economicDigest(), before);
  l.retract({ chain_ref: { network: "n", hash: "h1" }, known_at: T(2), reason: "reorg" }); assert.equal(read(l, 3).status, "missing");
  assert.equal(l.deliver({ ...m, items: [item({ chain_ref: { network: "n", hash: "h1" } })] }).counts.new, 1);
});
test("statuses stay distinct: missing, unavailable, stale, withheld, observed zero", () => {
  const l = mk(); assert.equal(read(l, 0).status, "missing");
  put(l, 1, item()); put(l, 6, fail({ event_id: "e2", observed_at: T(5) }));
  const f = read(l, 6); assert.equal(f.status, "unavailable"); assert.equal(f.value, null); assert.deepEqual(f.last_known, { value: "10", observed_at: T(0), age_seconds: 360 });
  put(l, 7, item({ subject_id: "zero", status: "observed_zero", value: "0", observed_at: T(7) })); const z = read(l, 7, { subject_id: "zero" }); assert.equal(z.status, "observed_zero"); assert.equal(z.value, "0");
  const old = read(l, 18, { subject_id: "zero" }); assert.equal(old.status, "stale"); assert.equal(old.value, null); assert.equal(old.last_known.value, "0"); assert.equal(read(l, 17, { subject_id: "zero" }).status, "observed_zero");
  put(l, 19, item({ subject_id: "lic", licence: "unknown", observed_at: T(19) })); const w = read(l, 19, { subject_id: "lic" }); assert.equal(w.status, "withheld"); assert.equal(w.value, null);
  put(l, 20, item({ subject_id: "d", status: "disputed", value: null, reason: "sources_disagree", observed_at: T(20) })); assert.equal(read(l, 20, { subject_id: "d" }).status, "disputed");
  put(l, 21, item({ subject_id: "lic", event_id: "e9", status: "unavailable", value: null, reason: "x", observed_at: T(21) })); assert.equal(read(l, 21, { subject_id: "lic" }).last_known, null, "a withheld value must not leak as last known");
});
test("item validation", () => {
  assert.equal(itemProblem(item()), null);
  for (const [o, why] of [[{ value: "0" }, "zero_status_mismatch"], [{ status: "observed_zero", value: "1" }, "zero_status_mismatch"], [{ value: 5 }, "bad_value"], [{ value: null }, "bad_value"], [{ status: "unavailable", value: "0", reason: "x" }, "value_on_non_observation"], [{ status: "unavailable", value: null }, "missing_reason"], [{ source_revision: 0 }, "bad_source_revision"], [{ observed_at: "2026-02-30T00:00:00Z" }, "bad_observed_at"], [{ status: "fine" }, "bad_status"], [{ raw_digest: "x" }, "missing_raw_digest"], [{ subject_id: "" }, "missing_subject_id"]]) assert.equal(itemProblem(item(o)), why);
  assert.equal(itemProblem(null), "malformed"); const l = mk(); assert.equal(put(l, 1, item(), null).result, "partial"); assert.equal(l.counts().dead, 1);
});
test("reorg: orphaned rows vanish from the moment it is known, the replacement counts once", () => {
  const l = mk(), ref = (hash) => ({ chain: "synthetic:1", position: 5, hash });
  put(l, 1, item({ chain_ref: ref("a") })); l.retract({ chain_ref: ref("a"), known_at: T(3), reason: "reorg" }); put(l, 3, item({ chain_ref: ref("b"), value: "20" }));
  assert.equal(read(l, 2).value, "10"); assert.equal(read(l, 3).value, "20"); assert.equal(l.retract({ chain_ref: ref("a"), known_at: T(4), reason: "reorg" }).result, "duplicate"); assert.equal(l.visible(T(4)).length, 1); assert.equal(l.counts().rows, 2);
});
test("cohorts: a partial crawl keeps the last complete cohort and shows its age", () => {
  const l = mk(); put(l, 1, item(), item({ partition: "p2" }));
  assert.deepEqual(l.publish({ run_id: "r1", known_at: T(1), asOf: T(1), manifest: { partitions: { p1: 1, p2: 1 } } }), { result: "published", problems: [] });
  const first = l.currentCohort(T(1)).cohort.digest;
  put(l, 12, item({ event_id: "e2", observed_at: T(12), value: "11" }));
  assert.deepEqual(l.publish({ run_id: "r2", known_at: T(12), asOf: T(12), manifest: { partitions: { p1: 1, p2: 1 } } }).problems, ["partition_incomplete:p2:0/1"]);
  assert.deepEqual(l.publish({ run_id: "r3", known_at: T(13), asOf: T(13), manifest: null }).problems, ["manifest_missing"]); assert.deepEqual(l.publish({ run_id: "r4", known_at: T(13), asOf: T(13), manifest: { partitions: {} } }).problems, ["manifest_empty"]);
  const c = l.currentCohort(T(13)); assert.equal(c.cohort.run_id, "r1"); assert.equal(c.cohort.digest, first); assert.equal(c.age_seconds, 720); assert.deepEqual(c.newer_incomplete.map((x) => x.run_id), ["r2", "r3", "r4"]);
  assert.equal(l.currentCohort(T(0)).cohort, null);
  put(l, 14, item({ event_id: "e2", observed_at: T(12), value: "11.5", source_revision: 2 }), item({ partition: "p2", event_id: "e2", observed_at: T(13) }));
  assert.equal(l.publish({ run_id: "r5", known_at: T(14), asOf: T(14), manifest: { partitions: { p1: 1, p2: 1 } } }).result, "published");
  assert.equal(l.currentCohort(T(14)).newer_incomplete.length, 0); assert.equal(l.currentCohort(T(13)).cohort.digest, first, "history is not rewritten"); assert.equal(l.publish({ run_id: "r5", known_at: T(14), asOf: T(14), manifest: null }).result, "duplicate");
});
test("identical upstream feeds are one source; disagreement is disputed", () => {
  const v = (source_id, value, upstream_group) => ({ source_id, value, upstream_group, status: "observed" }), c = (rs, tolerance = "0.01") => corroborate(rs, { tolerance });
  assert.equal(c([v("a", "100", "g"), v("b", "100", "g")]).status, "single_source"); assert.equal(c([v("a", "100", "g"), v("b", "100", "h")]).status, "corroborated");
  assert.equal(c([v("a", "100", "g"), v("b", "99", "h")]).status, "corroborated"); assert.equal(c([v("a", "100", "g"), v("b", "98.99", "h")]).status, "disputed"); assert.equal(c([v("a", "100", "g"), v("b", "50", "g")]).status, "disputed");
  assert.deepEqual(c([v("a", "100", undefined), v("b", "100", "h")]).unknown_upstream, ["a"]); assert.equal(c([v("a", "100", undefined), v("b", "100", "h")]).status, "single_source");
  assert.equal(c([{ status: "unavailable", value: null, source_id: "a" }]).status, "missing"); assert.equal(c([{ ...v("a", "0", "g"), status: "observed_zero" }, { ...v("b", "0", "h"), status: "observed_zero" }]).status, "corroborated");
});
test("lineage to raw bytes: intact, missing and altered", () => {
  const l = mk(), body = { price: "10" }, d = digest(body); put(l, 1, item({ raw_digest: d })); const row = l.visible(T(1))[0];
  assert.deepEqual(traceLineage(row, new Map([[d, body]])), { intact: true }); assert.equal(traceLineage(row, new Map()).reason, "raw_missing"); assert.equal(traceLineage(row, new Map([[d, { price: "11" }]])).reason, "raw_altered");
});
test("cache: errors are not misses, failures are never values, future knowledge is not served", async () => {
  const m = new Map(), kv = { get: async (k) => m.get(k) ?? null, put: async (k, v) => { m.set(k, v); } }, id = { subject_id: "x", cohort: "r1", policy: "v1" }, o = { now: T(1), freshSeconds: 60, failureSeconds: 10 };
  const good = { status: "observed", value: "10", observed_at: T(1), known_at: T(1) };
  assert.equal((await cacheGet(kv, id, { now: T(1), asOf: T(1) })).outcome, "miss"); assert.deepEqual(await cachePut(kv, id, good, o), { ok: true });
  assert.deepEqual(await cacheGet(kv, id, { now: T(1, 59), asOf: T(1) }), { outcome: "hit", reading: good }); assert.deepEqual(await cacheGet(kv, id, { now: T(2), asOf: T(2) }), { outcome: "stale", last_known: good });
  assert.equal((await cacheGet(kv, id, { now: T(1), asOf: T(0) })).outcome, "not_yet_known"); assert.equal((await cacheGet(kv, { ...id, cohort: "r2" }, { now: T(1), asOf: T(1) })).outcome, "miss");
  assert.equal((await cachePut(kv, id, { status: "unavailable", value: "0" }, o)).reason, "failure_with_value"); assert.equal((await cachePut(kv, id, { ...good, value: "0.00" }, o)).reason, "zero_status_mismatch"); assert.equal((await cachePut(kv, id, { status: "observed", value: "1" }, o)).reason, "known_at_required");
  const bad = { subject_id: "f", cohort: "r1", policy: "v1" }; await cachePut(kv, bad, { status: "unavailable", value: null, known_at: T(1) }, o); assert.equal((await cacheGet(kv, bad, { now: T(1, 9), asOf: T(1) })).reading.value, null); assert.equal((await cacheGet(kv, bad, { now: T(1, 10), asOf: T(1) })).outcome, "stale");
  const down = { get: async () => { throw new Error("kv down"); }, put: async () => { throw new Error("kv down"); } }; assert.equal((await cacheGet(down, id, { now: T(1), asOf: T(1) })).outcome, "error"); assert.equal((await cachePut(down, id, good, o)).reason, "store_error");
  for (const [k, v] of m) m.set(k, v.replace('"value":"10"', '"value":"99"')); assert.equal((await cacheGet(kv, id, { now: T(1), asOf: T(1) })).reason, "corrupt"); m.forEach((_, k) => m.set(k, "{")); assert.equal((await cacheGet(kv, id, { now: T(1), asOf: T(1) })).reason, "corrupt");
});

// ---- seeded fault rehearsal against a separately written expectation -------
const makePages = (r) => { const all = []; for (let e = 0; e < r.int(2, 12); e++) for (let v = 1; v <= r.int(1, 3); v++) { const value = r.int(1, 99); all.push(item({ subject_id: r.pick(["x", "y"]) + e, event_id: `e${e}`, source_revision: v, value: String(value) })); } const s = r.shuffle(all), size = r.int(1, 4), pages = []; while (s.length) pages.push(s.splice(0, size)); return pages; };
function expected(pages) { const best = {}; for (const i of pages.flat()) { const k = `${i.subject_id}|${i.event_id}`; if (!best[k] || i.source_revision > best[k].source_revision) best[k] = i; } return Object.fromEntries(Object.keys(best).sort().map((k) => [k, best[k].value])); }
const outcome = (l) => Object.fromEntries(l.visible(T(59)).map((x) => [`${x.fact.subject_id}|${x.fact.event_id}`, x.fact.value]).sort(([a], [b]) => (a < b ? -1 : 1)));
test("property: every fault plan converges on the fault-free ledger", () => {
  forAll({ seed: 31, runs: 400, gen: (r) => { const pages = makePages(r); return { pages, seed: r.int(0, 1e6), plan: Array.from({ length: r.int(0, 8) }, () => ({ page: r.int(0, pages.length - 1), fault: r.pick(FAULTS) })) }; },
    prop: ({ pages, plan, seed }) => {
      const mono = () => { let t = Date.parse(T(1)); return () => new Date((t += 1)).toISOString(); };
      const a = mk(), b = mk(); assert.equal(crawl(a, pages, { stream: "s", clock: mono(), rng: prng(seed) }).status, "complete");
      const r = crawl(b, pages, { stream: "s", plan, clock: mono(), rng: prng(seed), maxRetries: 10, crashAfter: seed % 4 }); assert.equal(r.status, "complete");
      assert.equal(a.economicDigest(), b.economicDigest()); assert.deepEqual(outcome(b), expected(pages)); assert.equal(b.counts().rows, pages.flat().length);
    } });
});
test("property: page and item order do not change the result", () => {
  forAll({ seed: 32, runs: 200, gen: (r) => { const pages = makePages(r); return { pages, other: r.shuffle(pages).map((p) => r.shuffle(p)) }; }, prop: ({ pages, other }) => { const go = (ps) => { const l = mk(); ps.forEach((p, i) => l.deliver({ attempt_id: `${i}`, known_at: T(1, i), items: p })); return l.economicDigest(); }; assert.equal(go(pages), go(other)); } });
});
test("exhausted retries stop with a reason and leave the checkpoint where it was", () => {
  const l = mk(), pages = [[item()], [item({ event_id: "e2" })]]; let t = Date.parse(T(1));
  const r = crawl(l, pages, { stream: "s", plan: Array(9).fill({ page: 1, fault: "timeout" }), clock: () => new Date((t += 1)).toISOString(), maxRetries: 3 }); assert.equal(r.status, "stopped"); assert.equal(r.at, 1); assert.equal(l.checkpoint("s"), 1); assert.equal(l.counts().rows, 1);
});
test("a seeded checkpoint defect is caught and reduced to one fault", () => {
  // Defect: the checkpoint is saved outside the page transaction, before it commits.
  const broken = () => { const l = mk(); let cp = 0; return { ...l, checkpoint: () => cp, deliver: (m) => { cp = m.checkpoint.cursor; return l.deliver(m); } }; };
  const pages = [[item()], [item({ event_id: "e2" }), item({ event_id: "e3" })], [item({ event_id: "e4" })]];
  // The crash ends the process here, so the next loop resumes from the saved checkpoint.
  const fails = (plan) => { const l = broken(); let t = Date.parse(T(1)); const clock = () => new Date((t += 1)).toISOString(); for (let i = l.checkpoint(); i < pages.length; i = l.checkpoint()) { const f = plan.find((p) => p.page === i)?.fault; try { l.deliver({ attempt_id: `${i}`, known_at: clock(), items: pages[i], checkpoint: { stream: "s", cursor: i + 1 }, interruptAfter: f === "crash_before_commit" ? 0 : Infinity }); } catch { /* process restarts */ } } return l.counts().rows !== 4; };
  const plan = [{ page: 0, fault: "timeout" }, { page: 2, fault: "duplicate_page" }, { page: 1, fault: "crash_before_commit" }, { page: 0, fault: "reordered_items" }];
  assert.deepEqual(smallestFailure(plan, fails), [{ page: 1, fault: "crash_before_commit" }]); assert.equal(smallestFailure([], fails), null);
});

// ---- regressions from the independent review -------------------------------
test("a cohort counts subjects that read as values, not rows", () => {
  const pub = (l, min, p1, run_id = "r") => l.publish({ run_id, known_at: T(min), asOf: T(min), manifest: { partitions: { p1 } } });
  const twice = mk(); put(twice, 1, item(), item({ event_id: "e2", value: "11" }), fail({ subject_id: "y" })); assert.deepEqual(pub(twice, 1, 2).problems, ["partition_incomplete:p1:1/2"]); assert.deepEqual(pub(twice, 1, ["x", "y"], "r2").problems, ["partition_incomplete:p1:1/2"]);
  const lost = mk(); put(lost, 1, item()); put(lost, 3, fail({ event_id: "e2", observed_at: T(3) })); assert.equal(pub(lost, 3, 1).result, "incomplete"); const lic = mk(); put(lic, 1, item({ licence: "unknown" })); assert.equal(pub(lic, 1, 1).result, "incomplete");
  const other = mk(); put(other, 1, item(), item({ subject_id: "z" })); assert.equal(pub(other, 1, ["x", "y"]).result, "incomplete"); assert.equal(pub(other, 1, ["x", "z"], "r2").result, "published"); assert.deepEqual(pub(other, 1, 0, "r3").problems, ["partition_expects_nothing:p1"]);
});
test("a backfill never replaces newer data, and a future as-of is refused", () => {
  const l = mk(), pub = (run_id, known, asOf) => l.publish({ run_id, known_at: T(known), asOf: T(asOf), manifest: { partitions: { p1: ["x"] } } }); put(l, 1, item()); put(l, 9, item({ event_id: "e2", observed_at: T(9), value: "20" }));
  assert.equal(pub("new", 9, 9).result, "published"); assert.equal(pub("backfill", 12, 1).result, "published"); assert.equal(l.currentCohort(T(12)).cohort.run_id, "new"); assert.throws(() => pub("future", 12, 20), /as_of_after_known_at/);
});
test("a block that becomes canonical again counts again from then on", () => {
  const l = mk(), chain_ref = { chain: "synthetic:1", position: 5, hash: "a" }; put(l, 1, item({ chain_ref })); const before = l.economicDigest(); l.retract({ chain_ref, known_at: T(2), reason: "reorg" }); assert.equal(read(l, 2).status, "missing"); assert.equal(l.restore({ chain_ref, known_at: T(3), reason: "reorg" }).result, "applied");
  assert.deepEqual([read(l, 1).value, read(l, 2).status, read(l, 3).value], ["10", "missing", "10"]); assert.equal(l.economicDigest(), before); assert.equal(l.restore({ chain_ref, known_at: T(4), reason: "x" }).result, "duplicate");
});
test("an attempt can be replayed after the clock moved, and one moment has one spelling", () => {
  const l = mk(), a = { attempt_id: "A", known_at: T(1), items: [item()] }; l.deliver(a); put(l, 5, item({ event_id: "e2", observed_at: T(4) })); assert.equal(l.deliver(a).result, "replayed");
  const m = mk(); put(m, 1, item()); assert.equal(put(m, 2, item({ observed_at: T(0).replace("Z", ".000Z") })).counts.duplicate, 1); assert.equal(m.counts().rows, 1);
});
test("a crawl that rejects items says so", () => { const r = crawl(mk(), [[item({ value: 5 })], [item()]], { stream: "s", clock: () => T(1), rng: prng(1) }); assert.equal(r.status, "complete_with_rejects"); assert.equal(r.rejected, 1); });
test("cache: a value ages from its observation, and contradictory readings are refused", async () => {
  const m = new Map(), kv = { get: async (k) => m.get(k) ?? null, put: async (k, v) => { m.set(k, v); } }, id = { subject_id: "x", cohort: "r1", policy: "v1" }, o = { now: T(30), freshSeconds: 60, failureSeconds: 10 }, good = { status: "observed", value: "10", observed_at: T(1), known_at: T(1) };
  await cachePut(kv, id, good, o); assert.equal((await cacheGet(kv, id, { now: T(30), asOf: T(30) })).outcome, "stale");
  for (const [x, reason] of [[{ status: "observed_zero", value: "5" }, "zero_status_mismatch"], [{ value: "0/1" }, "zero_status_mismatch"], [{ value: null }, "bad_value"], [{ status: "fine" }, "bad_status"], [{ observed_at: undefined }, "observed_at_required"], [{ status: "unavailable", value: null, known_at: undefined }, "known_at_required"]]) assert.equal((await cachePut(kv, id, { ...good, ...x }, o)).reason, reason, reason);
  await cachePut(kv, id, { status: "unavailable", value: null, known_at: T(30) }, o); assert.equal((await cacheGet(kv, id, { now: T(30), asOf: T(29) })).outcome, "not_yet_known");
});
test("second review: a backfill hides no newer failure, and retracted members are counted", () => {
  const l = mk(), chain_ref = { chain: "synthetic:1", position: 5, hash: "a" }, pub = (run_id, known, asOf, p1) => l.publish({ run_id, known_at: T(known), asOf: T(asOf), manifest: { partitions: { p1 } } }); put(l, 1, item({ chain_ref }));
  pub("bad", 6, 5, 2); pub("backfill", 7, 1, 1); assert.deepEqual(l.currentCohort(T(7)).newer_incomplete.map((x) => x.run_id), ["bad"]); assert.equal(l.currentCohort(T(7)).retracted_members, 0); l.retract({ chain_ref, known_at: T(8), reason: "reorg" }); assert.equal(l.currentCohort(T(8)).retracted_members, 1); assert.equal(l.currentCohort(T(7)).retracted_members, 0);
});
test("second review: the cache refuses readings from the future", async () => { const kv = { get: async () => null, put: async () => {} }, put1 = (x) => cachePut(kv, { subject_id: "x", cohort: "r", policy: "v" }, { status: "observed", value: "1", observed_at: T(1), known_at: T(1), ...x }, { now: T(5), freshSeconds: 60, failureSeconds: 10 }); assert.equal((await put1({ observed_at: T(2) })).reason, "time_order"); assert.equal((await put1({ observed_at: T(6), known_at: T(6) })).reason, "time_order"); assert.equal((await put1({})).ok, true); });
// ---- gaps found by the mutation run -----------------------------------------
test("every cache refusal says ok: false, and stores nothing", async () => {
  let puts = 0; const kv = { get: async () => null, put: async () => { puts++; } }, good = { status: "observed", value: "1", observed_at: T(1), known_at: T(1) }, o = { now: T(5), freshSeconds: 60, failureSeconds: 10 }, id = { subject_id: "x", cohort: "r", policy: "v" };
  for (const x of [{ status: "fine" }, { status: "unavailable", value: "1" }, { value: "x" }, { value: "0" }, { known_at: undefined }, { observed_at: undefined }, { observed_at: T(4) }]) assert.equal((await cachePut(kv, id, { ...good, ...x }, o)).ok, false, JSON.stringify(x)); assert.equal(puts, 0);
  assert.equal((await cachePut({ ...kv, put: async () => { throw new Error("down"); } }, id, good, o)).ok, false); assert.equal((await cachePut(kv, id, good, { ...o, now: T(1) })).ok, true, "a reading known this instant");
});
test("crawl: the retry limit is exact, and an interrupted or repeated page leaves no trace", () => {
  const go = (times, maxRetries) => crawl(mk(), [[item()]], { stream: "s", clock: () => T(1), rng: prng(1), maxRetries, plan: Array.from({ length: times }, () => ({ page: 0, fault: "timeout" })) }); assert.equal(go(2, 2).status, "complete"); assert.equal(go(3, 2).status, "stopped");
  for (const fault of FAULTS) { const l = mk(), r = crawl(l, [[item()], [item({ event_id: "e2" })]], { stream: "s", clock: () => T(1), rng: prng(1), plan: [{ page: 0, fault }] }); assert.equal(r.status, "complete", fault); assert.equal(l.counts().rows, 2, fault); }
});
test("lineage refusals say intact: false", () => { const l = mk(); put(l, 1, item({ raw_digest: digest({ a: 1 }) })); const row = l.visible(T(1))[0]; assert.equal(traceLineage(row, new Map()).intact, false); assert.equal(traceLineage(row, new Map([[row.fact.raw_digest, { a: 2 }]])).intact, false); });
test("the last known value is the latest one, and the same instant is settled the same way in any order", () => {
  const l = mk(); put(l, 5, item({ event_id: "e2", observed_at: T(3), value: "30" }), item({ event_id: "e1", observed_at: T(1), value: "10" }), item({ event_id: "e0", observed_at: T(2), value: "20" }), fail({ event_id: "e9", observed_at: T(4) })); assert.equal(read(l, 5).last_known.value, "30"); assert.equal(read(l, 5).status, "unavailable");
  const a = item({ event_id: "a", value: "1" }), b = item({ event_id: "b", value: "2" }), one = mk(), two = mk(); put(one, 1, a); put(one, 2, b); put(two, 1, b); put(two, 2, a); assert.equal(read(one, 2).value, read(two, 2).value);
  assert.throws(() => createLedger({ maxAgeSeconds: -1, allowedLicences: [] }), /max_age_required/); assert.throws(() => createLedger({ maxAgeSeconds: 1.5, allowedLicences: [] }), /max_age_required/); const zero = createLedger({ maxAgeSeconds: 0, allowedLicences: ["ok"] }); put(zero, 1, item({ observed_at: T(1) })); assert.equal(read(zero, 1).status, "observed");
});
test("cohorts: an unexpected subject blocks a named manifest, and the later of two equal periods is current", () => {
  const l = mk(), pub = (run_id, known, asOf, p1) => l.publish({ run_id, known_at: T(known), asOf: T(asOf), manifest: { partitions: { p1 } } }); put(l, 1, item(), item({ subject_id: "z" })); assert.equal(pub("extra", 1, 1, ["x"]).result, "incomplete");
  assert.equal(pub("first", 2, 1, ["x", "z"]).result, "published"); assert.deepEqual(l.currentCohort(T(2)).newer_incomplete, [], "an older failure for the same period is settled"); pub("second", 3, 1, ["x", "z"]); assert.equal(l.currentCohort(T(3)).cohort.run_id, "second"); pub("again", 4, 1, ["x"]); assert.deepEqual(l.currentCohort(T(4)).newer_incomplete.map((r) => r.run_id), ["again"]);
  const none = mk(); none.publish({ run_id: "only", known_at: T(1), asOf: T(1), manifest: null }); assert.deepEqual(none.currentCohort(T(1)).newer_incomplete.map((r) => r.run_id), ["only"]); assert.equal(l.currentCohort(T(4)).retracted_members, 0);
});
// ---- gaps found by the full mutation run -------------------------------------
test("two events at one instant are decided by name, never by arrival", () => {
  const same = [item({ event_id: "a", value: "1" }), item({ event_id: "b", value: "2", observed_at: T(0).replace("Z", ".000Z") }), item({ event_id: "c", value: "3" })], answers = new Set();
  for (const order of [[0, 1, 2], [2, 1, 0], [1, 2, 0], [1, 0, 2]]) { const l = mk(); order.forEach((i) => put(l, 1, same[i])); answers.add(read(l, 2).value); } assert.equal(answers.size, 1);
  const last = new Set(); for (const order of [[0, 1, 2], [2, 1, 0], [1, 2, 0]]) { const l = mk(); order.forEach((i) => put(l, 1, same[i])); put(l, 2, fail({ event_id: "f", observed_at: T(1) })); last.add(read(l, 2).last_known.value); } assert.deepEqual([...last], [...answers], "the value beside a failure follows the same rule");
});
test("an injected crash comes after exactly that many writes, and counts as a try", () => {
  const one = (interruptAfter) => { const l = mk(); try { return l.deliver({ attempt_id: "a", known_at: T(1), items: [item()], interruptAfter }).result; } catch (e) { assert.equal(l.counts().rows, 0); return e.message; } }; assert.deepEqual([0, 1, 2].map(one), ["injected_interruption", "injected_interruption", "applied"], "one row and one attempt are two writes");
  const go = (maxRetries) => { let t = Date.parse(T(1)); return crawl(mk(), [[item()]], { stream: "s", clock: () => new Date((t += 1)).toISOString(), rng: prng(1), maxRetries, plan: Array(2).fill({ page: 0, fault: "crash_before_commit" }) }); }; assert.equal(go(2).status, "complete"); assert.equal(go(1).reason, "retries_exhausted"); assert.equal(go(2).log.length, 3);
});
