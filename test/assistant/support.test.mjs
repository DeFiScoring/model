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

const verdictsOf = (cases) => {
  const n = { supported: { withheld: 0, needs_review: 0, literal: 0 }, unsupported: { withheld: 0, needs_review: 0, literal: 0 } };
  for (const c of cases) n[c.label][judgeSupport(c.claim, evidence(c.evidence)).verdict]++;
  return n;
};
test("later rules do not fall behind the first run on the second and third set, and accept nothing wrong", () => {
  for (const f of ["v2", "v3"]) {
    const { cases, first_run } = JSON.parse(readFileSync(new URL(`./claim-cases.${f}.json`, import.meta.url), "utf8")), n = verdictsOf(cases);
    assert.equal(n.unsupported.literal, 0, f);
    assert.ok(n.unsupported.withheld >= first_run.unsupported.withheld && n.supported.withheld <= first_run.supported.withheld, `${f} ${JSON.stringify(n)}`);
  }
});

test("a number that was converted, rounded or calculated goes to the reader, and a wrong one is withheld", () => {
  const rows = [
    // source, claim that is right, claim that is wrong, reason
    ["Logs are kept for 14 days.", "Logs are kept for two weeks.", "Logs are kept for three weeks.", "unsupported_number"],
    ["const POLL_MS = 5000;", "The poll runs every 5 seconds.", "The poll runs every 5000 seconds.", "unit_differs"],
    ["The fee is 15 bps.", "The fee is 0.15%.", "The fee is 1.5%.", "unsupported_number"],
    ["memory: 2048Mi", "The worker gets 2 GiB of memory.", "The worker gets 4 GiB of memory.", "unsupported_number"],
    ["Amounts are base units with 6 decimals. amount = 250000000", "The amount is 250 USDC.", "The amount is 250,000,000 USDC.", "scale_not_applied"],
    ["Inflow, USD thousands\n| W19 | 7,310 |", "The inflow was $7,310,000.", "The inflow was $7,310.", "scale_not_applied"],
    ["The cap went from 140,000 to 120,000.", "The cap fell by 20,000.", "The cap fell by 30,000.", "unsupported_number"],
    ["Use rose from 40% to 50%.", "Use rose by 10 percentage points.", "Use rose by 10 percent.", "unsupported_number"],
    ["The vault holds 4,213,000 USD.", "The vault holds 4.2 million USD.", "The vault holds 4.3 million USD.", "unsupported_number"],
    ["Updates stop at 13:42 UTC and resume at 15:07 UTC.", "Updates were off for 85 minutes.", "Updates were off for 95 minutes.", "unsupported_number"],
    ["Fees accrue at 0.02% per day.", "Fees accrue at 0.02% each day.", "Fees accrue at 0.02% per year.", "unit_differs"],
    ["wstETH market: cap 9,000 WETH\nrETH market: cap 2,500 WETH", "The rETH market has a cap of 2,500 WETH.", "The rETH market has a cap of 9,000 WETH.", "number_belongs_to_another_row"],
    ["About 3,200 swaps ran.", "About 3,200 swaps ran in total.", "Exactly 3,200 swaps ran.", "precision_overstated"],
    ["The delay is at least 24 hours.", "The delay is at least one day.", "The delay is at most 24 hours.", "bound_differs"],
    ["// const POLL_S = 15;\nconst POLL_S = 40;", null, "The poll runs every 15 seconds.", "source_shows_another_value"],
  ];
  for (const [source, right, wrong, why] of rows) {
    const quote = source.split("\n").at(-1);
    if (right) assert.deepEqual([judge(source, right, quote).verdict, judge(source, right, quote).reason], ["needs_review", undefined], right);
    assert.equal(reason(source, wrong, why === "source_shows_another_value" ? "const POLL_S = 15;" : why === "number_belongs_to_another_row" ? source.split("\n")[0] : quote), why, wrong);
  }
});

test("dates, clock times, versions and short addresses are compared by value", () => {
  const is = (want, ...a) => assert.equal(reason(...a), want, a[1]);
  is(null, "The change was announced on 2026-03-01.", "The change was announced on 1 March 2026.");
  is("date_not_in_evidence", "The change was announced on 2026-03-01.", "The change was announced on 3 January 2026.");
  is("date_has_another_role", "The change was announced on 2026-03-01.", "The change takes effect on 2026-03-01.");
  is("time_direction_differs", "Withdrawals stayed paused until block 18,200,000.", "Withdrawals are paused since block 18,200,000.");
  is(null, "The window opens at 14:00 UTC.", "The window opens at 16:00 CEST.");
  is("time_of_day_differs", "The window opens at 14:00 UTC.", "The window opens at 14:00 CEST.");
  is(null, "Fixed in 1.4.0.", "This was fixed in version 1.4.");
  is("other_version", "Fixed in 1.4.0.", "This was fixed in version 1.4.2.");
  is(null, `The router is 0x12ab${"0".repeat(32)}9fcd.`, "The router is 0x12ab…9fcd.");
  is("address_not_in_evidence", `The router is 0x12ab${"0".repeat(32)}9fcd.`, "The router is 0x12ab…9fce.");
});

test("the three wrong conclusions of the independent review are never settled by a rule", () => {
  assert.equal(reason("enabled: false", "The route serves customers today."), "live_state_not_shown_by_source");
  assert.equal(reason("enabled: false", "The protocol is safe for depositors."), "assurance_overstated");
  assert.equal(judge("a cache failure returns null", "A cache failure never returns null.").verdict, "needs_review");
});

test("a statement whose surroundings can turn it around is never literal", () => {
  const not = (source, text, quote) => assert.notEqual(judge(source, text, quote).verdict, "literal", source);
  not("// swap_open = true", "`swap_open` is true.", "swap_open = true");
  not("# swap_open: true\nother: 1", "`swap_open` is true.", "swap_open: true");
  not("/* swap_open = true */", "`swap_open` is true.", "swap_open = true");
  not("const a = 1; // swap_open = true", "`swap_open` is true.", "swap_open = true");
  not("## Rejected ideas\n\n- The vault pays out every hour.", "The vault pays out every hour.", "The vault pays out every hour.");
  not("## Rejected ideas\n\nThe vault pays out every hour.", "The vault pays out every hour.", "The vault pays out every hour.");
  not("It is false that:\nThe vault pays out every hour.", "The vault pays out every hour.", "The vault pays out every hour.");
  not("It is false that: The vault pays out every hour.", "The vault pays out every hour.", "The vault pays out every hour.");
  not("The next sentence is wrong. The vault pays out every hour.", "The vault pays out every hour.", "The vault pays out every hour.");
  assert.equal(judge("## Payouts\n\nThe vault pays out every hour. It keeps a reserve.", "The vault pays out every hour.", "The vault pays out every hour.").verdict, "literal");
  assert.equal(judge("// set by hand\nconst swap_open = true;", "`swap_open` is true.", "swap_open = true").verdict, "literal");
});

test("a value in a string or among old values, and any statement about safety, goes to a reader", () => {
  const is = (want, source, text, quote) => assert.equal(judge(source, text, quote).verdict, want, source);
  is("needs_review", "const FIXTURE = `\nswap_open = true\n`;", "`swap_open` is true.", "swap_open = true");
  is("needs_review", "write('swap_open = true');", "`swap_open` is true.", "swap_open = true");
  is("needs_review", "Old values:\n\nttl_s = 300", "`ttl_s` is 300.", "ttl_s = 300");
  is("needs_review", "## Old values\n\nttl_s = 300", "`ttl_s` is 300.", "ttl_s = 300");
  is("needs_review", "The pool is safe to use.", "The pool is safe to use.", "The pool is safe to use.");
  is("needs_review", "The contracts were audited in May.", "The contracts were audited in May.", "The contracts were audited in May.");
  is("literal", "Old values:\nttl_s: none\n\nmode = \"fast\"", "`mode` is \"fast\".", "mode = \"fast\"");
  is("needs_review", "const a = 'ttl_s = 200'; const ttl_s = 300;", "`ttl_s` is 300.", "const ttl_s = 300;");
});

test("a sign, a bound, a unit or a retraction is never lost on the way to literal", () => {
  const is = (want, source, text, quote = source) => { const r = judge(source, text, quote); assert.equal(r.verdict, want, `${source} => ${text}`); return r.questions; };
  for (const s of ["-5", "\u22125", "> 5", "~5", "\u2264 5", "&gt; 5", "+-5"]) is("needs_review", `The balance change is ${s} units.`, "The balance change is 5 units.");
  assert.ok(is("needs_review", "The balance change is -5 units.", "The balance change is 5 units.").includes("sign_or_bound_differs"));
  is("literal", "The balance change is -5 units.", "The balance change is -5 units.");
  is("needs_review", "The cap is 5 mUSD.", "The cap is 5 MUSD.");
  is("withheld", "The result is 2**3 units.", "The result is 23 units.");
  for (const s of ["The next sentence is outdated. The cap is 5 units.", "The cap is 5 units. This is no longer true.", "The cap is 5 units. But only on weekends.", "The cap is 5 units. It was changed in May.", "it is wrong to say\nthe cap is 5 units.", "The cap is 5 units"]) is("needs_review", s, "The cap is 5 units.", "cap is 5 units");
  assert.ok(is("needs_review", 'route_mode = "fixture"', "Customers already trade through this route.").includes("words_not_in_source"));
});

test("a value counts as literal only on a line that does nothing but set it, where nothing around limits it", () => {
  const is = (want, source, text = "`CAP_X` is 5.") => assert.equal(judge(source, text, source.split("\n").find((l) => l.includes("CAP_X")).trim()).verdict, want, source);
  for (const s of ["if (isTest) CAP_X = 5;", "let CAP_X = 5;", "let CAP_X = 5; CAP_X += 10;", "const CAP_X = 5 minutes", "CAP_X = 5 minutes", "CAP_X = 5;", "if (isTest) {\n  CAP_X = 5\n}", "if isTest:\n  CAP_X = 5", "[test]\nCAP_X = 5", "staging:\n  CAP_X: 5", "limits:\n  dev:\n    CAP_X: 5", "  CAP_X: 5", "CAP_X = 5\nCAP_X++", "CAP_X = 5\nCAP_X = 5", "const s = `\nCAP_X = 5\n`;", "const t = `\nCAP_X = 5", "// only for tests\nx ? y : z\nCAP_X = -5", "return { CAP_X: 5 };"]) is("needs_review", s);
  for (const s of ["CAP_X = 5", "const CAP_X = 5;", "export const CAP_X = 5;", "[limits]\nCAP_X = 5", "limits:\n  CAP_X: 5", '{\n  "limits": {\n    "CAP_X": 5\n  }\n}']) is("literal", s);
  is("literal", "CAP_X = -5", "`CAP_X` is -5.");
});

test("a question, a note, a fragment or a comment beside a statement sends it to a reader", () => {
  const is = (want, source, text, quote) => assert.equal(judge(source, text, quote).verdict, want, source);
  const open = "Withdrawals are open.";
  for (const s of ["Is it true? Withdrawals are open. No.", "Is it true? Withdrawals are open.", "Withdrawals are open. No.", "TODO: write that. Withdrawals are open.", "Myth. Withdrawals are open.", "Some say this: it works well. Withdrawals are open.", "Some say this:\n\nWithdrawals are open.", "Is it true?\n\nWithdrawals are open."]) is("needs_review", s, open, open);
  for (const s of ["// Example, do not use\nlimit: 5", "# example\nlimit: 5", "/* old */\nlimit: 5", "limit: 5 // only for tests", "limit: 5 # not used", "limit: 5\n// limit is overridden by the environment", "/* Limit comes from the host */\nlimit: 5"]) is("needs_review", s, "`limit` is 5.", "limit: 5");
  for (const s of [open, "The vault is on Base. Withdrawals are open. Fees are paid daily.", "Is it true?\n\nWe looked.\n\nWithdrawals are open."]) is("literal", s, open, open);
  is("literal", "// set by hand\nlimit: 5", "`limit` is 5.", "limit: 5");
});
