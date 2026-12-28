import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { suite, manifestProblems, ALLOCATION, developmentRecords } from "../../evaluation/protocol/suite.mjs";
import { verify, repairOracleProblems, schemaProblems } from "../../evaluation/protocol/cli.mjs";
import { fileMapProblems, runTrustedRepair } from "../../evaluation/protocol/exec.mjs";
import { scan, skeleton } from "../../evaluation/protocol/contamination.mjs";
import { assignSplits, components } from "../../evaluation/protocol/split.mjs";
import { rng } from "../../src/validation/kernel/prng.mjs";
import { canonicalJson } from "../../src/validation/kernel/canonical.mjs";
import quant from "../../evaluation/protocol/eval-answers/families/quant.mjs";
import chain from "../../evaluation/protocol/eval-answers/families/chain.mjs";
import protocol from "../../evaluation/protocol/eval-answers/families/protocol.mjs";
import engineering from "../../evaluation/protocol/eval-answers/families/engineering.mjs";
import { D } from "./helpers.mjs";

const codes = (s) => [...new Set(s.findings.map((f) => f.code))];

// ── suite ──────────────────────────────────────────────────────────────────
test("the committed suite equals a fresh build and every oracle holds", async () => assert.deepEqual(await verify(), []));

test("100 slots with the agreed allocation; each has a category, an oracle owner and a status, and none was run", () => {
  const { manifest } = suite();
  assert.deepEqual(manifestProblems(manifest), []);
  assert.deepEqual(ALLOCATION, { engineering: 35, protocol: 20, quant: 25, chain: 20 });
  assert.ok(manifest.slots.every((s) => s.run_status === "unrun" && s.adjudication === "pending_independent_review" && !s.qualification_eligible));
});
test("manifest rules catch a filled empty slot, a missing owner, a wrong allocation and unreviewed adjudication", () => {
  const m = structuredClone(suite().manifest);
  Object.assign(m.slots[0], { status: "empty", run_status: "run" });
  m.slots[1].oracle_owner = ""; m.slots[2].category = "chain"; m.slots[3].status = "adjudicated"; m.slots[4].qualification_eligible = true;
  const p = manifestProblems(m).join(" ");
  for (const x of ["empty_slot_not_unrun", "oracle_owner_missing", "allocation:engineering:34/35", "adjudicated_without_reviewer", "development_marked_eligible"]) assert.ok(p.includes(x), x);
  const all = (change) => { const c = structuredClone(suite().manifest); change(c); return manifestProblems(c); };
  assert.ok(manifestProblems({ slots: [], allocation: {}, adjudication_roles: {} }).length);
  assert.ok(all((c) => { c.slots = c.slots.filter((x) => x.category === "quant"); c.allocation = { quant: 25 }; }).includes("allocation_changed"));
  assert.ok(all((c) => { c.slots[0].adjudication = "agreed"; }).some((x) => x.startsWith("adjudication_mismatch")));
  assert.ok(all((c) => { c.adjudication_roles.independent_reviewer = c.adjudication_roles.author; c.slots.forEach((x) => { x.status = "adjudicated"; x.adjudication = "agreed"; }); }).some((x) => x.startsWith("adjudicated_without_reviewer")));
});
test("reference and cross-check agree on 60 further random instances of every family", () => {
  for (const f of [...quant, ...chain, ...protocol, ...engineering]) for (let i = 0; i < f.count; i++) for (let s = 0; s < 60; s++) {
    const x = f.make(rng(`extra:${f.family}:${s}`), i), before = canonicalJson(x);
    assert.equal(canonicalJson(f.reference(x)), canonicalJson(f.check(x)), `${f.family}[${i}] seed ${s}`);
    assert.equal(canonicalJson(x), before, `${f.family} changed its input`);
  }
});
test("tasks carry no answer, canary or test material", () => {
  const { tasks, answers } = suite(), text = JSON.stringify(tasks);
  for (const a of answers.answers) {
    assert.ok(!text.includes(a.canary));
    if (a.type === "repair") for (const b of [...Object.values(a.f2p), ...Object.values(a.p2p)]) assert.ok(!text.includes(JSON.stringify(b).slice(1, -1)), a.id);
  }
});
test("answers match the response format they are asked for", () => {
  const { tasks, answers } = suite();
  answers.answers.forEach((a, i) => { if (a.type === "json" && !a.expected.abstain) assert.deepEqual(Object.keys(a.expected).sort(), Object.keys(tasks.tasks[i].response).sort(), a.id); });
});
test("a wrong reference patch or a vacuous test is detected", async () => {
  const s = structuredClone(suite()), i = s.answers.answers.findIndex((a) => a.id === "eng-003");
  s.answers.answers = [s.answers.answers[i]];
  s.answers.answers[0].f2p.vacuous = "assert.ok(true);";
  s.answers.answers[0].reference = s.tasks.tasks.find((t) => t.id === "eng-003").input.files;
  const p = (await repairOracleProblems(s.answers, s.tasks)).join("\n");
  assert.match(p, /vacuous already passes/); assert.match(p, /reference fails/);
});
test("repair execution: hangs time out, an early exit is not a pass, and paths cannot leave the case", async () => {
  const spec = { files: { "a.mjs": "export const x = 1;\n" }, imports: 'import { x } from "./a.mjs";', f2p: { one: "assert.equal(x, 2);" }, p2p: {} };
  assert.equal((await runTrustedRepair(spec, { "a.mjs": "export const x = 2;" })).resolved, true);
  assert.equal((await runTrustedRepair(spec, { "a.mjs": "process.exit(0);\nexport const x = 2;" })).resolved, false);
  const hang = await runTrustedRepair(spec, { "a.mjs": "for (;;);\nexport const x = 2;" }, { timeoutMs: 500 });
  assert.match(hang.failures[0], /timeout/);
  for (const f of ["../a.mjs", "/etc/a.mjs", "b.mjs", "a/../a.mjs"]) assert.ok(fileMapProblems(spec.files, { [f]: "" }).length, f);
  assert.deepEqual(fileMapProblems(spec.files, {}), ["files_missing"]);
});
test("schemas refuse a repair case without a fail-to-pass test, and so does the runner", async () => {
  const a = structuredClone(suite().answers); a.answers.find((x) => x.type === "repair").f2p = {};
  assert.ok(schemaProblems("answers", a).length); assert.deepEqual(schemaProblems("answers", suite().answers), []);
  await assert.rejects(runTrustedRepair({ files: { "a.mjs": "" }, imports: "", f2p: {}, p2p: {} }, {}));
});
test("expected answers are written only outside the checkout", () => {
  const cli = fileURLToPath(new URL("../../evaluation/protocol/cli.mjs", import.meta.url)), run = (...x) => spawnSync(process.execPath, [cli, "answers", ...x], { cwd: fileURLToPath(new URL("../..", import.meta.url)) }).status;
  assert.equal(run(), 2); assert.equal(run("."), 2); assert.equal(run("evaluation/out"), 2);
  const dir = mkdtempSync(join(tmpdir(), "dsi-answers-"));
  try { assert.equal(run(dir), 0); assert.equal(JSON.parse(readFileSync(join(dir, "answers.v1.json"), "utf8")).answers.length, 100); } finally { rmSync(dir, { recursive: true }); }
});

// ── contamination and splits ───────────────────────────────────────────────
test("independent cases scan clean; an empty suite does not", () => {
  assert.ok(scan({ cases: [D("a", "development"), D("b", "heldout")] }).clean);
  assert.deepEqual(codes(scan({ cases: [] })), ["input_invalid"]);
  assert.deepEqual(codes(scan({ cases: [D("a", "development", { as_of: "2026-02-31T00:00:00Z" })] })), ["input_invalid"]);
});
test("exact, reformatted, near and renamed copies across splits are found", () => {
  const code = "export function pageCount(total, size) {\n  return Math.floor(total / size) + 1;\n}\n", renamed = "// tidy\nexport function nPages(count, per) { return Math.floor(count / per) + 7; }";
  assert.equal(skeleton(code), skeleton(renamed));
  const pair = (a, b) => codes(scan({ cases: [D("a", "development", a), D("b", "heldout", b)] }));
  assert.deepEqual(pair({ text: "same text here" }, { text: "same text here" }), ["exact_duplicate"]);
  assert.deepEqual(pair({ text: "Same  text, here!" }, { text: "same text here" }), ["normalized_duplicate"]);
  assert.deepEqual(pair({ code: [code], text: "alpha" }, { code: [renamed], text: "beta" }), ["renamed_duplicate"]);
  const long = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen";
  assert.deepEqual(pair({ text: long }, { text: `${long} seventeen` }), ["near_duplicate"]);
});
test("siblings and time order: shared family, root cause, lineage, or a heldout case that is not newer", () => {
  const pair = (o, h = {}) => codes(scan({ cases: [D("a", "development", o), D("b", "heldout", { ...o, ...h, text: "entirely different words for this one" })] }));
  assert.deepEqual(pair({ family: "f" }, { as_of: "2026-05-01T00:00:00Z" }), ["shared_family"]);
  assert.deepEqual(pair({ root_cause: "f" }, { as_of: "2026-05-01T00:00:00Z" }), ["shared_root_cause"]);
  assert.deepEqual(pair({ lineage: "f" }, { as_of: "2026-05-01T00:00:00Z" }), ["shared_lineage"]);
  assert.deepEqual(pair({ as_of: "2026-01-01T00:00:00Z" }), ["temporal_order"]);
});
test("disguised siblings: containment, look-alike letters, reordered files, edited labels and a shared prompt", () => {
  const long = D("base", "x").text, body = "export function f(a, b) { const c = a * b; if (c > 9) return c - a; return c + b; }", other = "export const g = (xs) => xs.filter((x) => x.ok).map((x) => x.id);";
  const pair = (a, b) => codes(scan({ cases: [D("a", "development", a), D("b", "heldout", b)] }));
  assert.deepEqual(pair({ text: long }, { text: `${D("p", "x").text} ${long} ${D("q", "x").text}` }), ["near_duplicate"]);
  assert.deepEqual(pair({ text: "same text over here" }, { text: "s\u0430me text \u043ever h\u0435re" }), ["normalized_duplicate"]);
  assert.deepEqual(pair({ code: [body, other] }, { code: [other.replaceAll("xs", "rows"), body.replace(";", "")] }), ["renamed_duplicate"]);
  assert.deepEqual(pair({ code: [body] }, { code: [`${other}\n${body.replace(/\bc\b/g, "zz")}`] }), ["renamed_duplicate"]);
  assert.deepEqual(pair({ family: "fam X" }, { family: "Fam  x " }), ["shared_family"]);
  assert.deepEqual(pair({ prompt: long }, { prompt: `${long} again` }), ["shared_prompt"]);
  assert.deepEqual(pair({ code: "text" }, {}), ["input_invalid"]);
});
test("every real sibling pair of the suite is caught after relabelling", () => {
  const byFamily = Map.groupBy(developmentRecords(), (c) => c.family); let pairs = 0;
  for (const g of byFamily.values()) for (let i = 1; i < g.length; i++) {
    const relabel = (c, split, n) => ({ ...c, split, family: `f${n}`, root_cause: `r${n}`, lineage: `l${n}`, as_of: split === "heldout" ? "2026-05-01T00:00:00Z" : "2026-01-01T00:00:00Z" });
    assert.ok(!scan({ cases: [relabel(g[0], "development", 1), relabel(g[i], "heldout", 2)] }).clean, g[i].id); pairs++;
  }
  assert.equal(pairs, 36);
});
test("every answer is found in a corpus, in each form a leak is likely to take", () => {
  const { answers } = suite(), corpora = [{ id: "clean:0", text: "nothing relevant is written here" }];
  for (const a of answers.answers) {
    const code = a.type === "repair" ? Object.values(a.reference).at(-1) : null, back = code ? null : Object.fromEntries(Object.entries(a.expected).reverse()), fence = "`".repeat(3);
    const forms = code ? [code, JSON.stringify({ text: code }), `prefix ${JSON.stringify(code)} suffix`, `export const unrelated = 1;\n${code}`]
      : [JSON.stringify(a.expected), JSON.stringify(back, null, 2), `notes\n${fence}json\n${JSON.stringify(back)}\n${fence}\nend`, `${JSON.stringify({ x: 1 })}\n${JSON.stringify({ row: a.expected })}`];
    forms.forEach((text, i) => corpora.push({ id: `${a.id}:${i}`, text }));
  }
  const hits = new Set(scan({ cases: developmentRecords(), answers: answers.answers, corpora }).findings.filter((f) => f.code === "answer_in_corpus").map((f) => `${f.a}>${f.b}`));
  for (const c of corpora.slice(1)) assert.ok(hits.has(`${c.id.split(":")[0]}>${c.id}`), c.id);
  assert.ok(![...hits].some((h) => h.endsWith("clean:0")));
});
test("a renamed solution is found inside a larger file; canaries and leaked tasks are found", () => {
  const { answers, tasks } = suite(), cases = developmentRecords(), a = answers.answers.find((x) => x.id === "eng-010"), ref = Object.values(a.reference)[0];
  const run = (text) => codes(scan({ cases, answers: [a], corpora: [{ id: "c", text }] }));
  assert.deepEqual(run(`const before = 1;\n${ref.replaceAll("Watchlist", "Names").replaceAll("address", "who")}\nconst after = 2;`), ["answer_in_corpus"]);
  assert.deepEqual(run(`x ${a.canary}`), ["canary_in_corpus"]);
  assert.deepEqual(run(cases[40].text), ["task_in_corpus"]);
  assert.deepEqual(run(cases[40].prompt), ["task_in_corpus"]);
  const near = cases.flatMap((c) => { const w = c.text.split(" "), m = Math.floor(w.length / 2); return [{ id: `${c.id}:mid`, text: w.map((x, i) => (i === m ? "changed" : x)).join(" ") }, { id: `${c.id}:end`, text: c.prompt.split(" ").slice(0, -1).join(" ") }]; });
  const found = new Set(scan({ cases, corpora: near }).findings.map((f) => `${f.a}>${f.b}`)); assert.deepEqual(near.filter((c) => !found.has(`${c.id.split(":")[0]}>${c.id}`)).map((c) => c.id), []);
  const published = scan({ cases, corpora: [{ id: "c", text: JSON.stringify(tasks) }] }).findings;
  assert.equal(new Set(published.map((f) => f.a)).size, 100);
});
test("a scan that could not look is not clean", () => {
  const cases = [D("a", "development"), D("b", "heldout")];
  for (const x of [{ corpora: null }, { corpora: [{ id: "c", text: " " }] }, { answers: [{ id: "a" }] }, { answers: [{ id: "zz", type: "json", expected: {} }] }]) assert.deepEqual(codes(scan({ cases, ...x })), ["input_invalid"]);
});
test("no public family resembles another", () => {
  const c = developmentRecords();
  assert.equal(components(c).length, new Set(c.map((x) => x.family)).size);
});
test("splits keep linked cases together and exclude components that span the cutoff", () => {
  const early = "2026-01-01T00:00:00Z", late = "2026-05-01T00:00:00Z";
  const mk = (id, as_of, o = {}) => ({ ...D(id, "x"), as_of, ...o });
  const r = assignSplits([mk("a", early), mk("b", late), mk("c", early, { family: "s" }), mk("d", late, { family: "s" }), mk("e", late, { lineage: "l" }), mk("f", late, { lineage: "l" })], { cutoff: "2026-03-01T00:00:00Z" });
  assert.deepEqual(r.assignment, { a: "development", b: "heldout", c: "excluded", d: "excluded", e: "heldout", f: "heldout" });
  // e and f stay together, but one lineage under two family names is one family, and the scan says so.
  assert.deepEqual(r.scan.findings.map((f) => [f.code, f.detail]), [["families_not_independent", "shared_lineage"]]);
});
