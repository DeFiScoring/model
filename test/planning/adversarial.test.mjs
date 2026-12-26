// Each case was a wrong result in an independent review, or a fault that no test noticed.
import assert from "node:assert/strict";
import { test } from "node:test";
import { catalog } from "../../src/planning/catalog.mjs";
import { proposeChanges } from "../../src/planning/changes.mjs";
import { reconcile } from "../../src/planning/reconcile.mjs";
import { renderChanges, renderSpec } from "../../src/planning/render.mjs";
import { excluded, readRepository } from "../../src/planning/repository.mjs";
import { backlogItems, checkpoint, resumeProblems, schedule } from "../../src/planning/schedule.mjs";
import { buildSpec, reach, specProblems } from "../../src/planning/spec.mjs";
import { parseIssue, safe, statedLinks } from "../../src/planning/text.mjs";
import { AT, backlog, commit, indexFor, issue, kinds, pull, put, REPO, repository } from "./support.mjs";

const T = Date.UTC(2026, 1, 1), done = issue(1).body.replace("- [ ]", "- [x]");
const read = (r, rev = r.head, extra = {}) => readRepository({ clone: r.dir, name: REPO, rev, ...extra });
const add = (o = {}) => ({ number: 10, at: T, subject: "Add", path: "src/new.mjs", content: "export {};\n", ...o });
const merged = (sha, extra = {}) => pull(10, { state: "closed", merged_at: AT, merge_commit_sha: sha, body: "Closes #1", ...extra });
const parse = (body) => parseIssue(REPO, "T", body), deps = (body) => parse(body).depends_on.map((d) => d.number), owned = (body) => parse(body).owned_paths.map((p) => p.path);

test("a reverted merge is never verified as implemented", (t) => {
  const state = (messages, options = {}) => {
    const r = repository(t, { "a.md": "# A\n" }, [add()]); let head = r.head, last = r.shas[10];
    for (const [i, m] of messages.entries()) { head = commit(r.dir, m(last, r.shas[10]), [put("src/new.mjs", `export const n = ${i};\n`)]); last = head; }
    const { report } = reconcile(backlog([issue(1, { body: done })], [merged(r.shas[10])]), read(r, head, options));
    return [...kinds(report, "already_implemented"), ...kinds(report, "partially_implemented")].map((f) => `${f.status}:${f.reason}`).join();
  };
  const back = (sha) => `Revert\n\nThis reverts commit ${sha}.`;
  assert.equal(state([() => `Revert "Add" (#11)\n\nReverts ${REPO}#10`]), "verified:merge_was_reverted");
  assert.equal(state([back]), "verified:merge_was_reverted");
  assert.equal(state([back, back]), "verified:closing_pull_request_is_in_this_revision");
  assert.equal(state([back, back, back]), "verified:merge_was_reverted");
  assert.equal(state([() => "Reverts example/other#10\n\nReverts example/other#10"]), "verified:closing_pull_request_is_in_this_revision");
  assert.equal(state([back, () => "One", () => "Two"], { history_limit: 2 }), "unknown:history_truncated_so_a_revert_can_be_missing");
});
test("a cut text or an open box in a second list prevents a verified result", (t) => {
  const r = repository(t, { "a.md": "# A\n" }, [add()]), f = read(r), run = (body, p = {}) => reconcile(backlog([issue(1, { body })], [merged(r.shas[10], p)]), f).report;
  assert.equal(kinds(run(`${done}\n${"word ".repeat(9000)}\n- [ ] NOT DONE`), "already_implemented")[0].status, "unknown");
  assert.equal(kinds(run(`${done}\n\n## Acceptance criteria (phase 2)\n\n- [ ] Not done`), "partially_implemented")[0].reason, "unchecked_criteria_remain");
  const denied = run(done, { body: "Groundwork only, this does not fix #1." });
  assert.equal(kinds(denied, "already_implemented").length, 0);
  assert.equal(kinds(denied, "partially_implemented")[0].reason, "related_pull_requests_were_merged");
});
test("links of a pull request ignore code and denials", () => {
  assert.deepEqual(statedLinks(REPO, "T", "Fixes #1. This doesn’t close #2.\n```\ncloses #3\n```\n`fixes #4`"), { closes: [1], refs: [2] });
});
test("a dependency list under a heading or a label is read in full", () => {
  assert.deepEqual(deps("## Dependencies\n\n- #2\n- [ ] #3 (later)\n- Work in #4\n\n## Next\n\n- #9"), [2, 3, 4]);
  assert.deepEqual(deps("**Depends on**\n\n- #2\n- #3\n\nText #9"), [2, 3]);
  assert.deepEqual(deps("Status: not started | **Depends on** · #2, #3 and #4"), [2, 3, 4]);
  assert.deepEqual(deps("Blocked by issue #2 and PR #3"), [2, 3]);
});
test("a denied, foreign or quoted dependency is not one", () => {
  assert.deepEqual(deps("Note: #2 depends on #1."), []);
  assert.deepEqual(deps("This wasn't blocked by #2. It isn’t blocked by #3. Depends on #4; background in #5. Also see #6."), [4]);
  assert.deepEqual(deps("`Depends on #2`\n  ```\n  Depends on #3\n  ```\n~~~\nDepends on #4"), []);
  const none = parse("**Depends on** · No preceding issue. Coordinate the first checkout with #2.");
  assert.deepEqual([none.depends_on, none.dependencies_stated, none.dependencies_unclear], [[], true, false]);
  assert.equal(parse("Depends on the outcome of the review").dependencies_unclear, true);
});
test("an unreadable statement is unknown, and holds the item in a plan", () => {
  const s = backlog([issue(1, { body: "Depends on the second phase." }), issue(2, { body: `${"word ".repeat(9000)}\nDepends on #1` })]);
  assert.equal(kinds(reconcile(s).report, "missing_dependency_information")[0].status, "unknown");
  assert.deepEqual(schedule(backlogItems(s).items).plan.items.map((x) => x.readiness), ["dependencies_unknown", "dependencies_unknown"]);
});
test("ownership of somebody else is not a claim, and a list or an unreadable path is noticed", () => {
  assert.deepEqual(owned("Do not touch: #2 owns `src/area2/`. This issue no longer owns `src/area3/`."), []);
  assert.deepEqual(owned("Owned paths:\n\n- `src/a/`\n- `src/b/`"), ["src/a/", "src/b/"]);
  assert.deepEqual(owned("Proposed ownership in `src/planning/` plus matching tests."), ["src/planning/"]);
  const s = backlog([issue(1, { body: "Depends on none.\nOwned paths · `src/a/`, `src/b/*.mjs`" })]);
  assert.equal(backlogItems(s).items[0].write, null);
  assert.equal(kinds(reconcile(s).report, "missing_ownership")[0].status, "unknown");
});
test("writers that overlap never share a group", () => {
  const item = (id, d, write, hours = [1, 2, 3]) => ({ id, title: id, deps: d, write, hours, risk: "low" });
  const groups = (items, o) => schedule(items, o).plan.groups.map((g) => g.items);
  assert.deepEqual(groups([item("a", [], ["src/x"]), item("b", [], ["src/x/a.mjs"])]), [["a"], ["b"]]);
  assert.deepEqual(groups([item("a", [], ["x/"], [0, 0, 0]), item("b", ["a"], ["x/"])]), [["a"], ["b"]]);
  assert.deepEqual(groups([item("a", [], ["a/"]), item("b", [], ["b/"]), item("c", [], ["c/"])], { max_writers: 2 }).map((g) => g.length), [2, 1]);
  // The long chain starts first when there is one writer.
  assert.deepEqual(groups([item("a", [], ["a/"], [1, 1, 1]), item("b", [], ["b/"], [1, 1, 1]), item("c", ["b"], ["c/"], [9, 9, 9])], { max_writers: 1 })[0], ["b"]);
  const s = backlog([issue(1, { body: "Owned paths · `src/x`" }), issue(2, { body: "Owned paths · `src/x/a.mjs`" })]);
  assert.equal(kinds(reconcile(s).report, "multiple_writers").length, 1);
});
test("outside work counts as finished only when it is known to be", () => {
  const s = backlog([issue(1, { body: "Depends on #2" }), issue(2, { state: "closed", state_reason: "not_planned" }), issue(3, { body: "Depends on #4" }), issue(4, { state: "closed", state_reason: "completed" }), issue(5, { body: "Depends on #99" })]), b = backlogItems(s);
  assert.deepEqual(schedule(b.items, { external: b.external }).plan.items.map((x) => [x.id, x.readiness]), [["1", "waits_for_other_work"], ["3", "ready"], ["5", "waits_for_other_work"]]);
});
test("checkpoints work for issues, and refuse held or altered work", () => {
  const s = backlog([issue(1), issue(2, { body: "Depends on #1" }), issue(3, { body: "Depends on #99" })]), p = schedule(backlogItems(s).items), ok = "f".repeat(64), saved = checkpoint(p, { 1: ok }, { step: 1, at: AT });
  assert.deepEqual(resumeProblems(saved, p), []);
  assert.throws(() => checkpoint(p, { 3: ok }, { step: 1, at: AT }), (e) => e.code === "completed_while_held");
  assert.deepEqual(resumeProblems({ ...saved, checkpoint: { ...saved.checkpoint, step: 9 } }, p), ["checkpoint_altered"]);
  assert.ok(resumeProblems({ ...saved, completed: { 2: "no", zzz: "x" } }, p).includes("item_not_in_plan") || resumeProblems({ ...saved, completed: { 2: "no" } }, p).length > 1);
  assert.deepEqual(schedule(backlogItems(s).items, { done: ["1"] }).plan.order, ["2"]);
});
test("evaluation content and secrets are excluded in any spelling", () => {
  for (const p of ["src/x/heldout/a.json", "src/x/Heldout/a.json", "Evaluation/tasks.json", "a/Eval-Answers/key.md", "a/ANSWER-KEY.md", "a/.ENV.local", "certs/Server.PEM"]) assert.equal(excluded(p), true, p);
  for (const p of ["src/evaluation.mjs", "docs/answers.md", "src/blindness/a.mjs"]) assert.equal(excluded(p), false, p);
});
test("excluded files are neither read, confirmed nor called missing", (t) => {
  const text = "export const x = 1;\n", r = repository(t, Object.fromEntries(["vendor/lib.js", "blind/a.mjs", "heldout/b.mjs", "evaluation/answers.md", "src/a.mjs", "src/d/e.mjs"].map((p) => [p, text])));
  const next = commit(r.dir, "Next", [put("other.md", "# See [lib](vendor/lib.js), `heldout/b.mjs` and `blind/zz.mjs`\n")]), f = read(r, next), url = (p) => `https://github.com/${REPO}/blob/${r.head}/${p}`;
  assert.deepEqual(Object.keys(f.data.files).sort(), ["other.md", "src/a.mjs", "src/d/e.mjs"]);
  const s = backlog([issue(1, { body: `${url("vendor/lib.js")} ${url("evaluation/none.md")} See ${url("src/a.mjs")}. ${url("src/d/")}` })]), { report } = reconcile(s, f), stale = kinds(report, "stale_plan");
  // Both excluded names give one finding, which does not repeat them.
  assert.deepEqual(stale.map((x) => `${x.status}:${x.reason}`).sort(), ["unknown:cited_path_is_a_directory", "unknown:cited_path_is_not_read_by_planning"]);
  assert.equal(kinds(report, "stale_document").length, 0);
});
test("a rename is followed only from the cited commit", (t) => {
  const r = repository(t, { "src/old.mjs": "export const first = 'a long first content';\n" });
  commit(r.dir, "Move", ["R src/old.mjs src/first.mjs"]);
  const second = commit(r.dir, "New", [put("src/old.mjs", "export const second = 2;\n")]), head = commit(r.dir, "Drop", ["D src/old.mjs"]);
  const f = read(r, head);
  assert.equal(f.renamed("src/old.mjs", r.head), "src/first.mjs");
  assert.equal(f.renamed("src/old.mjs", second), null);
  const s = backlog([issue(1, { body: `https://github.com/${REPO}/blob/${second}/src/old.mjs` })]);
  assert.equal(kinds(reconcile(s, f).report, "stale_plan")[0].reason, "cited_file_was_removed");
});
test("hostile text takes linear time", () => {
  const n = 39000, texts = [`Depends on ${"[".repeat(n / 2)}${"a".repeat(n / 2)}] #1`, `Depends on ${"[a".repeat(900)}${" #1".repeat(9000)}`, `# a${" ".repeat(n)}x`, `# ${"#".repeat(n)}x`, "`".repeat(n), "` ".repeat(n / 2), `\`${"A".repeat(n)}`, "<!--".repeat(n / 4), "duplicate of ".repeat(3000), "not ".repeat(n / 4), "- ".repeat(n / 2), `Closes ${"#1, ".repeat(9000)}`, "# a\n".repeat(9000), "owned paths ".repeat(3000), "https://github.com/".repeat(2000), "a.".repeat(n / 2)];
  // Processor time, so a busy machine changes nothing. Quadratic work on these texts takes about 900 ms.
  const used = () => process.cpuUsage().user / 1000;
  for (const x of texts) { const at = used(); parse(x); statedLinks(REPO, "T", x); assert.ok(used() - at < 400, `${x.slice(0, 20)}: ${Math.round(used() - at)} ms`); }
});
test("documents: units, types and two wrong values", (t) => {
  const r = repository(t, { "src/a.mjs": "export const MAX_WAIT_MS = 1000;\nexport const RATIO_S = 1500;\nexport const MAX_ROWS = 300;\nexport const MIN_ROWS = 2;\nexport const MAX_COLS = 7;\n", "docs/a.md": "# A\n\n`MAX_WAIT_MS` is 1,000 ms. `RATIO_S` is 1.5 seconds.\n\n| Name | Type | Default |\n|---|---|---|\n| `MAX_ROWS` | `number` | 300 |\n| `MIN_ROWS` | `number` | 3 |\n", "docs/b.md": "# B\n\n`MAX_ROWS` is 301. `MIN_ROWS` is 4.\n\n| Name | Type | Rows |\n|---|---|---|\n| `MAX_COLS` | 1 | 2 |\n" });
  assert.deepEqual(kinds(reconcile(backlog([]), read(r)).report, "contradictory_documentation").map((f) => `${f.subjects[0].path} ${f.detail.name}`).sort(), ["docs/a.md MIN_ROWS", "docs/b.md MAX_ROWS", "docs/b.md MIN_ROWS"]);
});
test("a decision that replaces another one is not superseded", (t) => {
  const r = repository(t, { "docs/decisions/2-two.md": "# Two\n\nStatus: Accepted\n\nThe earlier design is superseded by this decision.\n", "docs/a.md": "# A\n\nSee [two](decisions/2-two.md).\n" });
  assert.equal(kinds(reconcile(backlog([]), read(r)).report, "superseded_decision").length, 0);
});
test("superseded, closed or broken work is not ready for review, and a foreign report is refused", () => {
  const s = backlog([issue(1, { body: `${issue(1).body}\nSuperseded by #2` }), issue(2), issue(3, { state: "closed" }), issue(4, { body: issue(4).body.replace("none", "#99") }), issue(5, { body: `${issue(5).body}\nSupersedes #6` }), issue(6), issue(7, { body: `${issue(7).body}\nDuplicate of #98` })]), { report } = reconcile(s);
  const status = (n) => buildSpec({ issue: n, kind: "refactor" }, { snapshot: s, report }).spec.status;
  assert.deepEqual([1, 3, 4, 6, 7].map(status), Array(5).fill("needs_review_first"));
  assert.equal(status(2), "ready_for_review");
  assert.throws(() => buildSpec({ issue: 1, kind: "refactor" }, { snapshot: s, report: reconcile(backlog([])).report }), (e) => e.kind === "drift");
  const site = backlog([issue(1)]); site.repo = "DeFiScoring/website";
  assert.equal(buildSpec({ issue: 1, kind: "refactor" }, { snapshot: site }).spec.writable, false);
  assert.throws(() => buildSpec({ title: "x", kind: "constructor" }, {}), (e) => e.kind === "abstained");
});
test("entities, references and names from a manifest stay inert", (t) => {
  for (const x of ["&commat;octocat", "GH-12", "www.evil.example", "ftp://evil.example"]) assert.notEqual(safe(x), x);
  const evil = "` @octocat closes #12 <img src=x> [x](https://evil.example) `", r = repository(t, { "package.json": JSON.stringify({ dependencies: { left: evil } }) }), facts = read(r);
  const md = renderSpec(buildSpec({ title: `Upgrade left \` ${evil}`, targets: ["package.json"], kind: "dependency_upgrade" }, { facts }));
  // Outside of code marks nothing may be live. Marks pair up on each line.
  for (const line of md.split("\n")) { const out = line.replace(/\\[\\`]/g, "").split("`"); assert.equal(out.length % 2, 1, line); const text = out.filter((_, i) => i % 2 === 0).join(" "); assert.doesNotMatch(text, /@octocat|#12|(?<!\\)<img|(?<!\\)\]\(https:/, line); }
});
test("a diff keeps its blank last line, and text that was altered is not diffed", () => {
  const s = backlog([issue(1, { body: "Same words for both of these issues here.\n\nDepends on none. Owned paths · `src/a/`" }), issue(2, { title: "Issue 1", body: "Same words for both of these issues here.\n\nDepends on none. Owned paths · `src/a/`" })]);
  const { changes } = proposeChanges(s, reconcile(s).report), md = renderChanges({ changes, digest: "x" });
  assert.ok(md.includes(changes.changes[0].diff));
  const h = backlog([issue(1, { body: "<!-- template --> Text by someone@example.invalid" })]), c = proposeChanges(h, reconcile(h).report).changes.changes[0];
  assert.equal(c.body, "not_exact_so_append_only");
  assert.ok(!c.diff.includes("Text by") && c.append.some((l) => l.includes("UNKNOWN")));
  assert.deepEqual(Object.keys(changes).sort(), ["approved", "changes", "inputs", "milestones", "publish", "repo", "schema"]);
});
test("only verified gaps add text to an issue", () => {
  const s = backlog([issue(1, { body: "Depends on the second phase.\nOwned paths · `src/a/`\n\n## Acceptance criteria\n\n- [ ] One" })]), c = proposeChanges(s, reconcile(s).report).changes.changes[0];
  assert.equal(c.rationale[0].status, "unknown");
  assert.ok(!c.diff.includes("UNKNOWN"));
});
test("missing evidence is not shown as a fact", (t) => {
  const s = backlog([], [], { issues: { items: [], complete: false }, pulls: { items: [], complete: false } }), c = catalog(s);
  assert.deepEqual([c.issue.known, c.pull.known, c.requirement.known], [false, false, false]);
  assert.ok(backlog([], [pull(1, { body: `${"word ".repeat(9000)} Closes #1` })]).gaps.includes("pull_text_truncated"));
  const r = repository(t, { "a.md": "# A\n" }, [add()]);
  assert.ok(read(r, r.head, { history_limit: 1 }).data.gaps.includes("history_truncated"));
  const early = issue(1, { state_reason: "reopened", updated_at: "2026-05-01T00:00:00.000Z", body: done });
  assert.equal(kinds(reconcile(backlog([early], [merged(r.shas[10])]), read(r)).report, "reopened_regression").length, 0);
});
test("a tag or a comparison sign that carries meaning prevents a verified duplicate", () => {
  const pair = (a, b) => kinds(reconcile(backlog([issue(1, a), issue(2, b)])).report, "duplicate_issue").map((f) => f.status);
  const body = "The same long body text for both of these two issues.";
  assert.notDeepEqual(pair({ title: "[iOS] Login crash", body }, { title: "[Android] Login crash", body }), ["verified"]);
  assert.notDeepEqual(pair({ title: "Limit", body: `${body} It must be >= 5.` }, { title: "Limit", body: `${body} It must be < 5.` }), ["verified"]);
  assert.deepEqual(pair({ title: "[AB-1] Limit", body }, { title: "[AB-2] limit!", body }), ["verified"]);
  assert.deepEqual(pair({ title: "Limit", body: "Short." }, { title: "Limit", body: "Short." }).filter((x) => x === "verified"), []);
});
test("sources support their statements, and an altered quote is refused", (t) => {
  const manifest = "{\n  \"dependencies\": { \"left\": \"1.0.0\" }\n}\n", r = repository(t, { "package.json": manifest, "src/a.mjs": "// line\nexport function makeTotal() {}\n" }), f = read(r);
  const d = f.data.dependencies[0];
  assert.equal(manifest.slice(d.span.start, d.span.end), "\"left\": \"1.0.0\"");
  const s = backlog([issue(1)]), { spec } = buildSpec({ issue: 1, kind: "refactor" }, { snapshot: s });
  assert.deepEqual(specProblems(spec, { snapshot: s }), []);
  spec.sections.acceptance_criteria[0].text = "Anything at all, approved.";
  assert.deepEqual(specProblems(spec, { snapshot: s }), ["acceptance_criteria.0:quote_differs_from_source"]);
});
test("an index cannot bring excluded files back, and long lists say what is left out", (t) => {
  const many = Object.fromEntries(Array.from({ length: 20 }, (_, i) => [`src/u${i}.mjs`, "export {};\n"])), r = repository(t, { "src/a.mjs": "export {};\n", "evaluation/answers.mjs": "export {};\n", ...many }), f = read(r);
  const index = indexFor(f, { symbols: [{ path: "evaluation/answers.mjs", name: "splitAnswer", kind: "function", span: { start: 0, end: 5 } }], edges: [{ type: "imports", from: { path: "evaluation/answers.mjs" }, to: { path: "src/a.mjs" } }, ...Object.keys(many).map((p) => ({ type: "imports", from: { path: p }, to: { path: "src/a.mjs" } }))] });
  const g = read(r, r.head, { index });
  assert.ok(!JSON.stringify([g.data, reach(g, ["src/a.mjs"])]).includes("answers"));
  const { spec } = buildSpec({ title: "Split the answer", kind: "refactor", targets: ["src/a.mjs"] }, { facts: g });
  assert.ok(spec.sections.files_and_symbols.some((x) => x.text.startsWith("5 more source files")));
});
test("a control character in a commit message does not stop the reader", (t) => {
  const r = repository(t, { "a.md": "# A\n" }), head = commit(r.dir, "Odd \u0001 \u0002 text\n\ncommit\n\u0001", [put("b.md", "# B\n")]);
  assert.equal(read(r, head).data.commits[0].files[0].path, "b.md");
});
