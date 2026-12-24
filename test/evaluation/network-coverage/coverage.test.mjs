import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { COHORTS, coverage, ratio } from "../../../evaluation/network-coverage/coverage.mjs";
import { QUERY, SCENARIOS, SOURCE, prng, row, snapshot } from "../../../evaluation/network-coverage/generate.mjs";
import { SCHEMA, parseSnapshot } from "../../../evaluation/network-coverage/snapshot.mjs";

const S = (rows, over = {}) => ({ schema: SCHEMA, currency: "USD", sources: [SOURCE], rows, ...over });
const cap = (value) => ({ market_cap: { status: "observed", value } });
const BTC = { home_network: "bitcoin", family: "utxo" };
const refuses = (s, code, q = QUERY) => assert.throws(() => coverage(s, q), (e) => e.name === "DsiError" && e.code === code, code);
const view = (c) => (c.status === "withheld" ? { withheld: c.reason } : { shares: c.scenarios.map((s) => s.share.exact) });

const hand = JSON.parse(readFileSync(new URL("./hand-cases.v1.json", import.meta.url), "utf8")).cases;
for (const c of hand) test(`hand case: ${c.id}`, () => {
  const r = coverage(S(c.rows), { ...QUERY, ...c.query }).cohorts;
  assert.deepEqual(view(r.native), c.native); assert.deepEqual(view(r.all), c.all);
  if (c.without_claims) assert.deepEqual(view(r.without_claims), c.without_claims);
  if (c.at_most) assert.deepEqual(r.native.scenarios.map((s) => s.at_most.exact), c.at_most);
  if (c.assets) assert.equal(r.native.assets, c.assets);
});

test("inputs that cannot support the calculation are refused, without repeating them", () => {
  for (const v of ["", " ", "-3", "+3", "NaN", "Infinity", "1e9", "0x10", "1,000", "01", ".5", "5.", "1.0000000000000000001", "9".repeat(41), 5, null]) refuses(S([row(1, cap(v))]), "bad_decimal");
  for (const [over, code] of [
    [{ market_cap: null }, "bad_market_cap"], [{ market_cap: { status: "missing" } }, "missing_field"], [{ market_cap: { status: "missing", reason: "" } }, "missing_needs_reason"], [{ market_cap: { status: "missing", reason: "x", value: "0" } }, "unknown_field"],
    [{ asset_id: "" }, "bad_identity"], [{ asset_id: "SYN:A" }, "bad_identity"], [{ asset_id: "a b" }, "bad_identity"], [{ home_network: "Unknown" }, "bad_identity"], [{ home_network: "unknown" }, "family_without_network"],
    [{ asset_class: "Native_L1" }, "bad_asset_class"], [{ asset_class: "wrapped" }, "claim_needs_underlying"], [{ asset_class: "wrapped", represents: "syn:asset-1" }, "claim_needs_underlying"], [{ represents: "syn:x" }, "unexpected_underlying"],
    [{ effective_at: "2026-02-30T00:00:00Z" }, "bad_time"], [{ effective_at: "yesterday" }, "bad_time"], [{ first_known_at: "2025-12-31T00:00:00Z" }, "known_before_effective"], [{ effective_at: "2025-12-01T00:00:00Z", first_known_at: "2025-12-02T00:00:00Z" }, "known_before_retrieved"],
    [{ revision: 0 }, "bad_revision"], [{ rank: 1.5 }, "bad_rank"], [{ source_id: "other" }, "unknown_source"], [{ surprise: 1 }, "unknown_field"]]) refuses(S([row(1, over)]), code);
  refuses(S([row(1), row(1)]), "duplicate_observation"); refuses(S([row(1), row(1, cap("9"))]), "duplicate_observation");
  refuses(S([row(1), row(2, { family: "other" })]), "network_has_two_families");
  refuses(S([]), "empty_snapshot"); refuses(S([row(1)], { currency: "EUR" }), "bad_currency"); refuses(S([row(1)], { sources: [SOURCE, SOURCE] }), "duplicate_source"); refuses(S([row(1)], { sources: [{ ...SOURCE, rights: "free" }] }), "bad_source"); refuses(null, "bad_schema");
  assert.throws(() => coverage(S([row(1, { ...cap("secret-value"), asset_id: "syn:secret" })]), QUERY), (e) => !/secret/.test(e.message));
});

test("queries are checked, and a misspelled network is reported", () => {
  const s = S([row(1), row(2, BTC)]);
  for (const [q, code] of [[{ known_by: "2026-01-01T00:00:00Z" }, "known_by_before_as_of"], [{ max_age_s: undefined }, "bad_max_age"], [{ top_n: 0 }, "bad_top_n"], [{ scenarios: [] }, "no_scenarios"], [{ scenarios: [SCENARIOS[0], SCENARIOS[0]] }, "bad_scenario"], [{ scenarios: [{ id: "x", networks: ["unknown"], families: [] }] }, "bad_scenario"]]) refuses(s, code, { ...QUERY, ...q });
  refuses(s, "bad_query", null);
  assert.deepEqual(coverage(s, { ...QUERY, scenarios: [{ id: "x", networks: ["bitcoinn"], families: [] }] }).cohorts.all.scenarios[0].absent_names, ["bitcoinn"]);
  assert.equal(coverage(s, { ...QUERY, top_n: 3 }).cohorts.all.reason, "fewer_assets_than_requested");
});

test("names that match object internals are ordinary data", () => {
  const r = coverage(S([row(1, { ...cap("1"), home_network: "constructor", family: "hasownproperty" }), row(2, cap("3"))]), { ...QUERY, scenarios: [{ id: "x", networks: ["constructor"], families: [] }] });
  assert.equal(r.cohorts.all.scenarios[0].share.exact, "1/4");
});

test("ranks never change a share, and contradictions are listed", () => {
  const s = (a, b, c) => coverage(S([row(1, { ...cap("9"), rank: a }), row(2, { ...cap("5"), rank: b }), row(3, { ...cap("5"), rank: c })]), QUERY);
  for (const [ranks, want] of [[[1, 2, 2], []], [[1, 2, 3], []], [[1, 3, 2], []], [[2, 1, 3], ["syn:asset-1"]], [[1, 1, 2], ["syn:asset-2"]]]) assert.deepEqual(s(...ranks).rank_conflicts, want, String(ranks));
  assert.deepEqual(s(1, 2, 2).cohorts, s(2, 1, 3).cohorts);
});

test("every rank conflict is listed, against the lowest cap of any better rank", () => {
  const conflicts = (...xs) => coverage(S(xs.map(([rank, v], i) => row(i, { ...cap(v), rank }))), QUERY).rank_conflicts;
  assert.deepEqual(conflicts([1, "5"], [2, "10"], [3, "7"]), ["syn:asset-1", "syn:asset-2"]); assert.deepEqual(conflicts([1, "9"], [2, "8"], [3, "7"]), []); assert.deepEqual(conflicts([1, "9"], [1, "5"], [2, "7"]), ["syn:asset-1", "syn:asset-2"]);
});

test("a row that nobody knew yet changes nothing, not even names and families", () => {
  const late = { effective_at: "2026-06-01T00:00:00Z", first_known_at: "2026-06-01T00:00:00Z" }, q = { ...QUERY, scenarios: [{ id: "x", networks: ["bitcoin"], families: [] }] };
  const before = coverage(S([row(1)]), q), after = coverage(S([row(1), row(2, { ...BTC, ...late }), row(1, { family: "renamed", revision: 2, ...late })]), q);
  assert.deepEqual(after.cohorts, before.cohorts); assert.deepEqual(after.cohorts.all.scenarios[0].absent_names, ["bitcoin"]);
});

test("odd input types are refused with a stated error", () => {
  const holes = [row(1)]; holes.length = 3;
  for (const s of [undefined, 5, [], S(null), S([null]), S([[]]), S(["x"]), S(holes), S([row(1, { rank: undefined })]), S([row(1, { represents: undefined })]), S([row(1, { asset_id: { toString: () => "a" } })]), S([row(1, { market_cap: [] })]), S([row(1)], { sources: [null] }), S([row(1)], { sources: [{ ...SOURCE, raw_sha256: [SOURCE.raw_sha256] }] }), S([row(1)], { sources: [{ ...SOURCE, raw_sha256: Symbol("x") }] }), S([row(1)], { sources: [{ ...SOURCE, retrieved_at: 5 }] })]) assert.throws(() => coverage(s, QUERY), (e) => e.name === "DsiError");
  refuses(S([row(1)]), "unknown_query_field", { ...QUERY, topN: 1 }); refuses(S([row(1)]), "bad_scenario", { ...QUERY, scenarios: [, SCENARIOS[0]] }); // eslint-disable-line no-sparse-arrays
});

test("claims whose underlying asset is absent are listed", () => {
  const w = (represents) => coverage(S([row(1), row(2, { asset_class: "wrapped", represents })]), QUERY).claims_without_underlying;
  assert.deepEqual(w("syn:asset-1"), []); assert.deepEqual(w("syn:elsewhere"), ["syn:asset-2"]);
});

test("the result carries its provenance and grants nothing", () => {
  const r = coverage(S([row(1)], { sources: [SOURCE, { ...SOURCE, id: "unused", rights: "restricted" }] }), QUERY);
  assert.deepEqual(r.sources, [SOURCE]); assert.equal(r.admits_network, false); assert.equal(r.purpose, "research"); assert.equal(r.may_publish_figures, true);
  for (const rights of ["unreviewed", "restricted"]) assert.equal(coverage(S([row(1)], { sources: [{ ...SOURCE, rights }] }), QUERY).may_publish_figures, false);
  assert.deepEqual(coverage(S([row(1), row(2, { first_known_at: "2026-02-01T00:00:00Z" })]), QUERY).not_yet_known, ["syn:asset-2"]);
  assert.ok(!/score|grade|probability/.test(JSON.stringify(r)));
});

test("properties hold on 400 generated snapshots", () => {
  const value = (t) => { const [n, d] = t.split("/").map(BigInt); return [n, d]; }, le = (a, b) => a[0] * b[1] <= b[0] * a[1];
  let computed = 0;
  for (let i = 0; i < 400; i++) {
    const s = snapshot(`prop:${i}`, 1 + (i % 30), { missing: i % 4 ? 0 : 5, revisions: 30 }), r = coverage(s, QUERY);
    assert.equal(coverage({ ...s, rows: prng(`order:${i}`).shuffle(s.rows) }, QUERY).digest, r.digest, "row order");
    for (const name of Object.keys(COHORTS)) {
      const c = r.cohorts[name]; if (c.status !== "computed") continue; computed++;
      const [, any, btc] = c.scenarios.map((x) => value(x.share.exact));
      for (const x of c.scenarios) assert.ok(le([0n, 1n], value(x.share.exact)) && le(value(x.share.exact), value(x.at_most.exact)) && le(value(x.at_most.exact), [1n, 1n]), "bounds");
      assert.ok(le(any, btc), "adding a family never lowers a share");
      const parts = c.families.map((f) => value(f.share.exact)), [n, d] = parts.reduce(([a, b], [x, y]) => [a * y + x * b, b * y], [0n, 1n]); assert.equal(n, d, "families add up to one");
    }
    // The same units everywhere cancel: multiplying every cap by 10 changes no ratio.
    const ten = (r0) => (r0.market_cap.status === "missing" ? r0 : { ...r0, market_cap: { status: "observed", value: r0.market_cap.value.includes(".") ? String(BigInt(r0.market_cap.value.replace(".", "")) / 1n) : r0.market_cap.value } });
    if (s.rows.every((x) => /\.\d\d$/.test(x.market_cap.value ?? "0.00"))) assert.deepEqual(coverage({ ...s, rows: s.rows.map(ten) }, QUERY).cohorts, r.cohorts);
  }
  assert.ok(computed > 900, String(computed));
});

test("a later correction never changes what was known earlier", () => {
  for (let i = 0; i < 100; i++) {
    const s = snapshot(`late:${i}`, 12), before = coverage(s, QUERY), k = i % s.rows.length;
    const more = { ...s, rows: [...s.rows, { ...s.rows[k], ...cap("123456789"), revision: 9, first_known_at: "2026-01-03T00:00:01Z" }] };
    const after = coverage(more, QUERY); assert.deepEqual(after.cohorts, before.cohorts); assert.equal(after.rows_digest, before.rows_digest); assert.notEqual(after.snapshot_digest, before.snapshot_digest);
    assert.notEqual(coverage(more, { ...QUERY, known_by: "2026-01-04T00:00:00Z" }).rows_digest, before.rows_digest);
  }
});

test("which row is in force at the boundary", () => {
  const share = (rows, q = {}) => { const c = coverage(S([row(1, cap("5")), ...rows]), { ...QUERY, ...q }).cohorts.native; return c.reason ?? c.scenarios[0].share.exact; };
  const b = (value, over) => row(2, { ...BTC, ...cap(value), ...over }), day = (d) => `2026-01-0${d}T00:00:00Z`;
  assert.equal(share([b("3"), b("15", { effective_at: "2026-01-02T00:00:01Z", first_known_at: "2026-01-02T00:00:01Z" })]), "5/8", "a state after as_of is not used, even when it is known");
  assert.equal(share([b("3", { revision: 7 }), b("15", { effective_at: day(2), first_known_at: day(2) })]), "1/4", "a newer state beats a higher revision of an older one");
  assert.equal(share([b("3")], { max_age_s: 86400 }), "5/8", "exactly the maximum age is still fresh"); assert.equal(share([b("3")], { max_age_s: 86399 }), "missing_market_cap");
  assert.equal(share([b("3")], { top_n: 2 }), "5/8", "the cut can equal the number of assets");
});

test("ratios round half to even", () => {
  assert.deepEqual(ratio(2n, 6n), { exact: "1/3", decimal: "0.333333333333" });
  assert.equal(ratio(1n, 2n * 10n ** 12n).decimal, "0.000000000000"); assert.equal(ratio(3n, 2n * 10n ** 12n).decimal, "0.000000000002"); assert.equal(ratio(5n, 5n).exact, "1/1"); assert.equal(ratio(0n, 5n).exact, "0/1");
});

test("the separate Python implementation agrees on every case", (t) => {
  const jobs = [...hand.filter((c) => !c.query.top_n && !["stale-cap", "unclassified-asset"].includes(c.id)).map((c) => ({ snapshot: S(c.rows), query: { ...QUERY, ...c.query } })), ...Array.from({ length: 600 }, (_, i) => ({ snapshot: snapshot(`py:${i}`, 1 + (i % 50), { missing: i % 5 ? 0 : 4, revisions: 25 }), query: QUERY }))];
  const r = spawnSync("python3", ["-I", new URL("./reference.py", import.meta.url).pathname], { input: JSON.stringify(jobs), encoding: "utf8", maxBuffer: 2 ** 28 });
  if (r.error?.code === "ENOENT") return t.skip("python3 is not installed");
  assert.equal(r.status, 0, r.stderr);
  JSON.parse(r.stdout).forEach((want, i) => {
    const got = coverage(jobs[i].snapshot, jobs[i].query).cohorts;
    for (const name of Object.keys(want)) assert.deepEqual(got[name].status === "withheld" ? { reason: got[name].reason } : { scenarios: got[name].scenarios.map(({ absent_names: _, ...x }) => x) }, want[name], `${i} ${name}`);
  });
});

test("parsing does not depend on key order", () => {
  const a = row(1), b = Object.fromEntries(Object.entries(a).reverse());
  assert.equal(parseSnapshot(S([a])).digest, parseSnapshot(S([b])).digest);
});
