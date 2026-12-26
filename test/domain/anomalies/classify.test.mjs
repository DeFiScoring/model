import test from "node:test";
import assert from "node:assert/strict";
import { CATEGORIES, ABSTAINED } from "../../../src/domain/anomalies/classify.mjs";
import { FAMILIES } from "../../../src/domain/anomalies/synthetic.mjs";
import { score } from "../../../src/domain/anomalies/evaluate.mjs";
import { time } from "../../../src/domain/anomalies/observation.mjs";
import { atTick, custom, dev, kinds, of, run, SUBJECT } from "./support.mjs";

test("each development family gets its expected category and cause, on two seeds", () => {
  for (const family of Object.keys(FAMILIES)) for (const seed of ["test-1", "test-2"]) {
    const x = dev(family, seed), r = run(x), s = score(x, { events: r.events, tick_ms: 60_000 });
    assert.deepEqual(s.labels.filter((l) => !l.detected || l.cause_right === false).map((l) => l.subject), [], `${family} ${seed}`);
    assert.equal(s.quiet.alarmed, 0, `${family} ${seed}: false alarm in a quiet stretch`);
    if (!x.labels.length) assert.ok(r.verdicts.every((v) => v.category === "none"), `${family} ${seed}`);
  }
});

test("every verdict cites exact records that were known at the time, and abstentions name the rivals", () => {
  for (const family of Object.keys(FAMILIES)) {
    const x = dev(family), by = new Map(x.records.map((r) => [r.id, r]));
    for (const v of run(x).verdicts) {
      assert.ok(CATEGORIES.includes(v.category));
      for (const f of [v, ...v.findings]) {
        if (f.category !== "none") assert.ok(f.evidence.length, `${family} ${f.cause} has no evidence`);
        for (const e of f.evidence) assert.ok(time(by.get(e.id).first_known_at) <= time(v.at), `${family}: ${e.id} was not known at ${v.at}`);
        assert.equal(ABSTAINED.includes(f.category), f.alternatives.length > 0, `${family} ${f.cause}`);
        if (ABSTAINED.includes(f.category) || f.category === "none") assert.equal(f.certainty, null);
      }
    }
  }
});

test("a mirror cannot corroborate, not even when it starts to claim another upstream", () => {
  const x = dev("mirrored_jump"), lie = { ...x, records: x.records.map((r) => (r.provider === "feed.d" && time(r.effective_at) >= time(x.start) ? { ...r, upstream: "up.nine" } : r)) };
  for (const r of [run(x), run(lie)]) {
    assert.ok(kinds(r).includes("insufficient_evidence/dependent_observations"));
    assert.ok(!kinds(r).some((k) => k.startsWith("legitimate")));
  }
});
test("a node that moves behind another one's upstream confirms nothing, and undoes nothing that was confirmed", () => {
  const x = dev("reorganization"), first = x.records.find((r) => r.event === "reorg"), rest = x.records.filter((r) => r.event !== "reorg"), report = (source, upstream) => ({ ...first, id: `${first.id}.${source}`, source, upstream, basis: "reported" });
  const says = (...reports) => kinds(run({ ...x, records: [...rest, ...reports] })), CONFIRMED = "chain_incident/reorganization", OPEN = "insufficient_evidence/unconfirmed_reorganization";
  const two = [report("node.x", "up.nodes-x"), report("node.y", "up.nodes-y")]; assert.ok(says(...two).includes(CONFIRMED)); assert.ok(!says(two[0]).includes(CONFIRMED)); assert.ok(says(two[0]).includes(OPEN));
  for (const [a, b] of [["up.nodes-x", "up.nodes-x"], ["up.shared", "up.shared"]]) { const k = says(report("node.x", a), report("node.y", b)); assert.ok(!k.includes(CONFIRMED), a); assert.ok(k.includes(OPEN), a); }
  // Both nodes share an upstream right after they confirmed it on their own.
  const later = rest.map((r) => (r.type === "chain" && time(r.first_known_at) > time(first.first_known_at) ? { ...r, upstream: "up.shared" } : r)), all = (records) => kinds(run({ ...x, records: [...records, ...two] })); assert.deepEqual(all(later), all(rest));
});
test("a source without a known upstream adds no independence", () => {
  const x = dev("market_jump"), blind = { ...x, records: x.records.filter((r) => r.type === "chain" || ["feed.a", "feed.b"].includes(r.provider)).map((r) => (r.provider === "feed.b" ? { ...r, upstream: null } : r)) };
  const k = kinds(run(blind));
  assert.ok(k.includes("insufficient_evidence/dependent_observations") && !k.some((y) => y.startsWith("legitimate")));
});

test("a reported reorganization counts only from two independent sources", () => {
  const x = dev("unconfirmed_reorganization"), reorg = x.records.find((r) => r.event === "reorg"), again = (source, upstream) => ({ ...x, records: [...x.records, { ...reorg, id: "chain.y.reorg.1", source, upstream }] });
  assert.ok(kinds(run(again("node.y", "up.nodes-y"))).includes("chain_incident/reorganization"));
  assert.ok(!kinds(run(again("node.x", "up.nodes-x"))).includes("chain_incident/reorganization"));
  assert.ok(!kinds(run(again("node.new", "up.new"))).includes("chain_incident/reorganization"), "a source without calibrated lineage proves nothing");
});
test("a replaced finalized block is named as such", () => {
  const x = dev("reorganization"), reorg = x.records.find((r) => r.event === "reorg"), head = x.records.findLast((r) => r.event === "finalized" && time(r.first_known_at) < time(reorg.first_known_at));
  const old = x.records.find((r) => r.block?.hash === reorg.orphaned[0]).block;
  const r = run({ ...x, records: [...x.records, { ...head, id: "chain.x.finalized.bad", block: old, effective_at: old.time, first_known_at: head.first_known_at.replace("Z", "") + (head.first_known_at.includes(".") ? "Z" : ".001Z") }] });
  assert.ok(kinds(r).includes("chain_incident/finalized_block_replaced"));
});

test("zero dispersion uses the floor: below it nothing, above it a change", () => {
  const at = (ppm) => kinds(run(custom({ noise: 0, level: ({ i, si }) => (si === 0 && i >= 20 ? ppm : 0) })));
  assert.ok(at(1_500).every((k) => k === "none/null"));
  assert.ok(at(1_501).includes("legitimate_change/independent_agreement"));
  assert.ok(at(-1_501).includes("legitimate_change/independent_agreement"));
});

test("chains are isolated: an incident on one network leaves the other unchanged", () => {
  const quiet = custom({}, { network: "net.other" });
  for (const family of ["reorganization", "chain_halt", "provider_outage", "shared_upstream_error"]) {
    const x = dev(family), both = { ...x, records: [...x.records, ...quiet.records.map((r) => ({ ...r, id: `${r.id}.other`, ...(r.correction_of ? { correction_of: `${r.correction_of}.other` } : {}) }))] };
    const alone = run(quiet).verdicts, joint = run(both).verdicts;
    assert.ok(joint.filter((v) => v.subject.startsWith("net.other")).every((v) => v.category === "none"), family);
    assert.equal(joint.filter((v) => v.subject.startsWith("net.other")).length, alone.length);
    assert.deepEqual(joint.filter((v) => v.subject === SUBJECT).map((v) => v.cause), run(x).verdicts.filter((v) => v.subject === SUBJECT).map((v) => v.cause), family);
  }
});

test("the last valid observation survives an incident and is labelled as not current", () => {
  const x = dev("all_sources_failed"), r = run(x), k = kinds(r), from = k.indexOf("unknown/all_sources_failed"), v = of(r, from + 10), before = of(r, from - 5);
  assert.equal(v.last_valid.current, false);
  assert.ok(time(v.last_valid.effective_at) >= time(before.last_valid.effective_at) && time(v.last_valid.effective_at) < time(v.at));
  assert.ok(x.records.some((o) => o.id === v.last_valid.id && o.value === v.last_valid.value));
  const wrong = run(dev("outlier_feed")).verdicts.filter((y) => y.subject === SUBJECT && y.category === "provider_incident");
  assert.ok(wrong.length && wrong.every((y) => y.last_valid.provider !== "feed.c"), "an outlier must never become the last valid value");
});

test("one odd reading is not yet a fault, two are", () => {
  const off = (n) => kinds(run(custom({ reading: (o, x) => (x.provider === "feed.c" && x.si === 0 && x.i >= 20 && x.i < 20 + n ? { ...o, value: (Number(o.value) * 1.02).toFixed(8) } : o) })));
  assert.ok(off(1).every((k) => k === "none/null"));
  assert.ok(off(2).includes("provider_incident/diverging"));
});

test("a wrong protocol or a missing one is never used as a value", () => {
  const swap = (protocol) => run(custom({ reading: (o, x) => (x.provider === "feed.c" && x.i >= 20 && x.i < 30 ? { ...o, protocol } : o) }));
  assert.equal(of(swap("protocol.other"), 25).cause, "identity_conflict");
  assert.equal(of(swap(null), 25).cause, "missing_metadata"); assert.equal(of(swap(null), 25).category, "provider_incident");
});
test("without calibration for a subject there is no attribution", () => {
  const x = dev("market_jump"), other = run(x, { calibrated: undefined }), alien = { ...x, records: [...x.records, ...x.records.filter((r) => r.subject === "market.one" && time(r.effective_at) >= time(x.start)).map((r) => ({ ...r, id: `${r.id}.new`, subject: "market.new" }))] };
  const r = run(alien);
  assert.equal(other.verdicts.length, 160);
  assert.ok(r.verdicts.filter((v) => v.subject.includes("market.new")).every((v) => v.category === "insufficient_evidence" && v.cause === "no_calibration"));
  assert.equal(atTick(0), x.start);
});
test("an unknown schema is harmless only while independent sources confirm the value", () => {
  const swap = (providers, n = 1n) => custom({ providers, reading: (o, x) => (x.provider === "feed.b" && x.i >= 20 ? { ...o, schema_revision: "schema.v2", value: n === 1n ? o.value : `${o.value.split(".")[0]}000.00000000` } : o) });
  assert.ok(kinds(run(swap(undefined))).every((k) => k === "none/null"));
  assert.ok(kinds(run(swap(undefined, 1000n))).includes("provider_incident/schema_change"));
  assert.ok(kinds(run(swap({ "feed.b": "up.two", "feed.c": "up.three" }))).includes("provider_incident/schema_change"), "one other source is not confirmation");
});
