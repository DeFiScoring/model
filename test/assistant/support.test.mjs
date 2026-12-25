import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { judgeSupport } from "../../src/assistant/support.mjs";
import { normalValue, statedValues } from "../../src/assistant/values.mjs";

const evidence = (texts, contested = false) => new Map(Object.entries(texts).map(([k, text]) => [k, { text, contested: contested ? Object.keys(texts).filter((x) => x !== k) : [] }]));
const judge = (source, text, quote = source, o = {}) => judgeSupport({ text, quote, evidence: o.cite ?? ["E1"] }, evidence({ E1: source, ...(o.more ?? {}) }, o.contested));
const reason = (...a) => judge(...a).reason ?? null;

test("a wrong conclusion from a genuine quote is withheld when a fixed rule shows it", () => {
  const rows = [
    ["negation_left_out", "This figure is not a score of the protocol's health.", "This figure shows the protocol's health."],
    ["other_chain", "The pool on Base holds the reserve.", "The pool on Arbitrum holds the reserve."],
    ["chain_not_in_evidence", "The pool holds the reserve.", "The Polygon pool holds the reserve."],
    ["testnet_left_out", "The router was tried on Base Sepolia.", "The router was tried on Base."],
    ["other_version", "The v2 market has 3 assets.", "The v3 market has 3 assets."],
    ["address_not_in_evidence", "The router is 0xaaaaaa.", "The router is 0xabcdef."],
    ["past_state_shown_as_present", "The endpoint was removed in the spring.", "The endpoint returns positions."],
    ["time_direction_differs", "The grant runs until 2026-03-01.", "The grant runs from 2026-03-01."],
    ["date_not_in_evidence", "The parameter changed on 2026-03-01.", "The parameter changed in March 2025 and again on 2026-03-01."],
    ["order_of_dates_is_wrong", "Dates: 2026-03-01 and 2026-02-01.", "The change of 2026-03-01 came before 2026-02-01."],
    ["unit_differs", "const delay_ms = 300;", "The delay is 300 seconds."],
    ["unit_differs", "The fee is 30 bps.", "The fee is 30%."],
    ["comparison_is_wrong", "Limits: 200 and 300.", "The limit of 200 is higher than 300."],
    ["comparison_is_wrong", "The limit went from 200 to 300.", "The limit fell from 200 to 300."],
    ["cause_not_in_evidence", "Volume fell in the week of the upgrade.", "The upgrade caused the fall in volume."],
    ["assurance_overstated", "The audit covered two contracts.", "The contracts are secure."],
    ["assurance_overstated", "The suite has 40 tests.", "The code was audited."],
    ["model_ability_not_in_evidence", "The model reads text.", "The model detects reentrancy bugs."],
    ["live_state_not_shown_by_source", "routes: [quote, swap]", "Users can swap on this route."],
  ];
  for (const [want, source, text] of rows) {
    const had = reason(source, text);
    // The date rule for the month runs on the numbers first.
    assert.ok(had === want || (want === "date_not_in_evidence" && had === "unsupported_number"), `${text} -> ${had}`);
  }
});

test("two sources that disagree have to be shown as disagreeing", () => {
  const o = { more: { E2: "A later study finds no effect." }, contested: true };
  assert.equal(reason("One study finds an effect.", "Studies find an effect.", "One study finds an effect.", o), "one_sided_claim");
  assert.equal(reason("One study finds an effect.", "Studies find an effect.", "One study finds an effect.", { ...o, cite: ["E1", "E2"] }), "disagreement_not_stated");
  const said = judge("One study finds an effect.", "One study finds an effect, while a later one disagrees.", "One study finds an effect.", { ...o, cite: ["E1", "E2"] });
  assert.deepEqual([said.verdict, said.questions.includes("sources_disagree")], ["needs_review", true]);
});

test("only a whole repeated statement or an assigned value counts as literal", () => {
  const is = (want, ...a) => assert.equal(judge(...a).verdict, want, a[1]);
  is("literal", "The limit is 300 seconds. It can change.", "The limit is 300 seconds.", "The limit is 300 seconds");
  is("literal", "const ttl_s = 300;", "`ttl_s` is 300.");
  is("literal", "const TTL = 24 * 60 * 60; // 86400", "`TTL` is 86400.");
  // The same words out of their condition say something else.
  is("needs_review", "If the oracle stops, the pool is drained.", "The pool is drained.", "the pool is drained");
  is("needs_review", "The audit found no critical issues in two files.", "The audit found no critical issues.", "The audit found no critical issues");
  is("needs_review", "ttl_s = 300;\nttl_s = 900;", "`ttl_s` is 300.", "ttl_s = 300;");
  is("needs_review", "The keeper pays the vault.", "The vault pays the keeper.");
  assert.ok(judge("The fee may rise on Base.", "The fee will rise.", "The fee may rise on Base").questions.includes("condition_or_doubt_left_out"));
});

test("values are found where a line states them, and nowhere else", () => {
  const at = (text, name = "ttl_s") => statedValues(Buffer.from(text), name).map((v) => [v.line, v.value]);
  assert.deepEqual(at('ttl_s = 300\n"ttl_s": 0x10,\n`ttl_s` is 5 and\nttl_s: "a b"'), [[1, "300"], [2, "16"], [3, "5"], [4, '"a b"']]);
  for (const t of ["if (ttl_s === 300)", "ttl_s = base + 1", "ttl_s = 300 + x", "other_ttl_s = 300", "ttl_s: number", "x.ttl_s = 3", "ttl_s is not 300"]) assert.deepEqual(at(t), [], t);
  assert.deepEqual(["86_400", "24*60*60", "1e3", "10n", "1.50", "x"].map(normalValue), ["86400", "86400", "1000", "10", "1.5", null]);
  assert.equal(normalValue("115792089237316195423570985008687907853269984665640564039457584007913129639935"), "115792089237316195423570985008687907853269984665640564039457584007913129639935");
});

test("the set written by someone else keeps its result: nothing unsupported is ever called literal", () => {
  const { cases, first_run } = JSON.parse(readFileSync(new URL("./claim-cases.v1.json", import.meta.url), "utf8"));
  const n = { supported: { withheld: 0, needs_review: 0, literal: 0 }, unsupported: { withheld: 0, needs_review: 0, literal: 0 } };
  for (const c of cases) {
    const ev = new Map(Object.entries(c.evidence).map(([k, text]) => [k, { text, contested: (c.contested ?? []).filter((p) => p.includes(k)).flat().filter((x) => x !== k) }]));
    n[c.label][judgeSupport(c.claim, ev).verdict]++;
  }
  assert.equal(n.unsupported.literal, 0);
  assert.ok(n.unsupported.withheld >= first_run.unsupported.withheld, JSON.stringify(n));
  assert.ok(n.supported.withheld <= first_run.supported.withheld, JSON.stringify(n));
});

test("the time to judge grows with the text, not faster", () => {
  const line = "The reserve factor of the market is 1000 bps on Base since 2026-01-01, unless the owner changes it. ";
  const run = (k) => { const source = line.repeat(k), t = process.hrtime.bigint(); for (let i = 0; i < 20; i++) judge(source, "The reserve factor is 1000 bps on Base.", line.trim()); return Number(process.hrtime.bigint() - t) / 1e6; };
  run(50); const one = Math.min(run(100), run(100), run(100)), two = Math.min(run(200), run(200), run(200));
  assert.ok(two < one * 5 + 20, `${one} ms, then ${two} ms`);
});
