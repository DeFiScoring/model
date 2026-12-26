import test from "node:test";
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import path from "node:path";
import { cacheFrom, createClient, recordingTransport, replayTransport } from "../../../src/connectors/github/client.mjs";
import { buildPacket, invalidations } from "../../../src/connectors/github/packet.mjs";
import { cleanPath } from "../../../src/connectors/github/sanitize.mjs";
import { collect, links } from "../../../src/connectors/github/snapshot.mjs";
import { main } from "../../../src/cli/dsi.mjs";
import { tempDir } from "../../support/repo.mjs";
import { sanitize } from "../../../src/connectors/github/sanitize.mjs";
import { AT, REPO, SHA, job, pull, run, transport, world } from "./fake.mjs";

const FILE = ".github/workflows/ci.yml", CHECK = [{ name: "Check", workflow: FILE }], TOKEN = `ghp_${"a".repeat(36)}`;
const PLAN = { scope: { read: ["src/"], write: ["src/parser/"], exclude: [] }, profile: "repository-analyst", budget: { max_steps: 5, max_wall_ms: 1000, max_tokens: 0, max_files: 0, max_changed_lines: 0 }, maxAgeMs: 3600000, at: "2026-01-02T00:30:00.000Z" };
const snap = async (w, options = {}) => (await collect(createClient({ repo: REPO, transport: transport(w) }), { issue: 7, required: CHECK, ...options })).snapshot;
const packet = async (w, options = {}, plan = {}) => buildPacket(await snap(w, options), { ...PLAN, ...plan }).packet;
const HEAD = { sha: SHA.head, ref: "mine", repo: { full_name: REPO } }, mine = (over = {}) => pull(5, { head: HEAD, files: ["src/parser/a.mjs"], ...over });
/** The plan's own pull request with one passed run, and more runs if given. */
function own(over = {}, extra = []) { const r = run(1, { head_sha: SHA.head, event: "pull_request" }); return world({ pulls: [mine()], runs: [r, ...extra.map((x) => x.run)], jobs: { 1: [job(1, r, "Check", "success")], ...Object.fromEntries(extra.map((x) => [x.run.id, x.jobs])) }, ...over }); }

test("a newer attempt that started during the read makes the check unknown", async () => {
  const r = run(1), ci = (await snap(world({ runs: [r], jobs: { 1: [job(1, r, "Check", "success", 1), job(2, r, "Check", null, 2)] } }))).ci;
  assert.deepEqual([ci.result, ci.checks[0].state, ci.checks[0].reason, ci.gaps], ["incomplete", "unknown", "newer_attempt_started", ["newer_attempt_started"]]);
});

test("two earlier jobs with one name do not carry a pass into a rerun", async () => {
  const r = run(1, { run_attempt: 2 }), jobs = (n) => [job(1, r, "Check", "success", 1), ...(n === 2 ? [job(2, r, "Check", "failure", 1)] : []), job(3, r, "Lint", "success", 2)], ci = async (n) => (await snap(world({ runs: [r], jobs: { 1: jobs(n) } }))).ci.checks[0];
  assert.equal((await ci(1)).state, "passed"); assert.deepEqual([(await ci(2)).state, (await ci(2)).reason], ["unknown", "ambiguous_name"]);
});

test("a cut job list never passes", async () => {
  const r = run(1), jobs = [job(1, r, "Check", "success"), job(2, r, "a", "success"), job(3, r, "b", "success")];
  const ci = (await snap(world({ jobs: { 1: jobs }, fault: (u) => (/jobs.*page=2/.test(u) ? { status: 502 } : null) }))).ci;
  assert.equal(ci.result, "incomplete"); assert.ok(ci.gaps.includes("jobs_incomplete"), ci.gaps.join());
});

test("the verdict names the ref, the commit and the called workflows of each run", async () => {
  const r = run(1, { path: `${FILE}@refs/heads/main`, referenced_workflows: [{ path: "example/ci/.github/workflows/z.yml@v1", sha: SHA.other }, { path: "example/ci/.github/workflows/a.yml@main", sha: "main" }] }), ci = (await snap(world({ runs: [r], jobs: { 1: [job(1, r, "Check", "success")] } }))).ci;
  assert.equal(ci.result, "passed");
  assert.deepEqual(ci.workflows, [{ run_id: 1, workflow: FILE, ref: "refs/heads/main", commit: SHA.base, called: [{ path: "example/ci/.github/workflows/a.yml@main", sha: null }, { path: "example/ci/.github/workflows/z.yml@v1", sha: SHA.other }] }]);
});

test("job names, titles and paths from GitHub lose secrets and hidden characters", async () => {
  const r = run(1), w = world({ issue: { ...world().issue, title: `Repair ${TOKEN}\u202e` }, pulls: [pull(1, { title: `x ${TOKEN}`, files: [`docs/${TOKEN}.md`] })], jobs: { 1: [job(1, r, "Check", "success"), job(2, r, `other ${TOKEN}\u200b`, "success")] } });
  const s = await snap(w), text = JSON.stringify(s); assert.ok(!text.includes(TOKEN) && !text.includes("\u202e") && !text.includes("\u200b"));
  assert.deepEqual(cleanPath("src/a.mjs"), { path: "src/a.mjs", altered: false }); assert.deepEqual(cleanPath(`src/${TOKEN}/a\u200b.mjs`), { path: "src/[token]/a.mjs", altered: true });
});

test("a path that cannot be compared makes the list of files incomplete", async () => {
  for (const f of ["", "/etc/x", "src/../x", "a\\b", "src/a\u0000", "src/a\u200b.mjs"]) assert.deepEqual((await packet(world({ pulls: [pull(1, { files: [f] })] }))).blocked_by, ["changed_paths_incomplete"], JSON.stringify(f));
  const short = await packet(world({ pulls: [pull(1, { files: ["a", "b"] })], fault: (u) => (/\/pulls\/1$/.test(u) ? { body: JSON.stringify({ ...pull(1), changed_files: 3 }) } : null) }));
  assert.deepEqual(short.blocked_by, ["changed_paths_incomplete"], "GitHub says that there are more files");
});

test("GitHub's other ways to name an issue are links, and similar text is not", () => {
  const of = (t) => { const l = links(REPO, t); return [l.closes, l.refs]; };
  assert.deepEqual(of("Fixes GH-42"), [[42], []]); assert.deepEqual(of("Closes issue #42"), [[42], []]); assert.deepEqual(of("Fixes [#42](https://github.com/example/app/issues/42)"), [[42], []]); assert.deepEqual(of("Fixes issues #1 & #2, GH-3"), [[1, 2, 3], []]);
  assert.deepEqual(of("Implements #4. Addresses #5"), [[], [4, 5]]);
  for (const t of ["Fixes other/app#4", "prefixes #4", "Fixes XGH-4", "See #4", "Fixes [the bug](https://example.org/#4)"]) assert.deepEqual(of(t), [[], []], t);
});

test("a long body is read to its end, and a longer one is cut and says so", async () => {
  const late = `${"x ".repeat(30000)}\nFixes #7`; assert.ok(late.length > 60000);
  assert.deepEqual((await packet(world({ pulls: [pull(1, { body: late })] }))).conflicts.map((c) => c.kind), ["pull_request_for_same_issue"]);
  const cut = await packet(world({ pulls: [pull(1, { body: `${"x ".repeat(33000)}\nFixes #7` })] })); assert.deepEqual([cut.status, cut.blocked_by], ["blocked", ["pull_request_text_incomplete"]]);
  const issue = await packet(world({ issue: { ...world().issue, body: "x ".repeat(33000) } })); assert.ok(issue.gaps.some((g) => g.startsWith("issue_") && g.includes("trunc")), issue.gaps.join());
});

test("the plan's own head that moves during the read blocks the plan", async () => {
  let n = 0; const p = await packet(own({ fault: (u) => (/\/pulls\/5$/.test(u) ? { body: JSON.stringify({ ...mine(), changed_files: 1, head: { ...HEAD, sha: n++ ? SHA.next : SHA.head } }) } : null) }), { pull: 5 });
  assert.deepEqual(p.blocked_by, ["revision_moved_during_snapshot"]);
});

test("a pull request that changes its own required workflow says so", async () => {
  assert.ok(!(await packet(own(), { pull: 5 })).gaps.includes("required_workflow_changed_by_this_pull_request"));
  assert.ok((await packet(own({ pulls: [mine({ files: ["src/parser/a.mjs", FILE] })] }), { pull: 5 })).gaps.includes("required_workflow_changed_by_this_pull_request"));
});

test("a merge queue result is a second verdict, bound to the queue commit and the pull request", async () => {
  const q = (over = {}, conclusion = "success") => { const r = run(2, { event: "merge_group", head_sha: SHA.queue, head_branch: `gh-readonly-queue/main/pr-5-${SHA.base}`, conclusion, ...over }); return own({}, [{ run: r, jobs: [job(9, r, "Check", conclusion)] }]); }, ask = (w) => packet(w, { pull: 5, queue: SHA.queue });
  const good = await ask(q()); assert.deepEqual([good.ci.result, good.queue_ci.result, good.queue_ci.sha, good.queue_ci.event, good.gaps.filter((g) => g.startsWith("queue_"))], ["passed", "passed", SHA.queue, "merge_group", []]);
  const other = await ask(q({ head_branch: `gh-readonly-queue/main/pr-6-${SHA.base}` })); assert.equal(other.queue_ci.result, "incomplete"); assert.ok(other.gaps.includes("queue_commit_not_bound_to_pull_request"));
  const failed = await ask(q({}, "failure")); assert.deepEqual([failed.ci.result, failed.queue_ci.result], ["passed", "failed"]); assert.ok(failed.gaps.includes("queue_ci_failed"));
  const push = await ask(q({ event: "push" })); assert.equal(push.queue_ci.result, "incomplete");
  assert.deepEqual(invalidations(good, await snap(q({}, "failure"), { pull: 5, queue: SHA.queue }), PLAN), ["queue_ci_changed"]);
  // The queue tested an older head, or squashed: its branch still names the pull request.
  const moved = await ask({ ...q(), parents: [SHA.next, SHA.head] }); assert.deepEqual([moved.queue_ci.result, moved.gaps.includes("queue_commit_has_another_base")], ["incomplete", true]);
  for (const parents of [[SHA.base, SHA.other], [SHA.base], null]) {
    const old = { ...q(), parents: parents ?? [] }, late = await ask(old); assert.deepEqual([late.queue_ci.result, late.gaps.filter((g) => g.startsWith("queue_") && !g.endsWith("another_base"))], ["incomplete", ["queue_ci_not_proven", "queue_commit_not_bound_to_head"]]);
  }
  const again = await snap(q({ head_sha: SHA.next }), { pull: 5, queue: SHA.next }); assert.deepEqual(invalidations(good, again, PLAN), ["queue_commit_changed"]); assert.deepEqual(invalidations(good, await snap(q(), { pull: 5 }), PLAN), ["queue_commit_changed"]);
  await assert.rejects(snap(world(), { queue: SHA.queue }), { code: "queue_needs_a_pull_request" }); await assert.rejects(snap(own(), { pull: 5, queue: "main" }), { code: "bad_queue_commit" });
});

test("a named artifact that is missing, changed or perhaps on another page is reported", async () => {
  const a = (name, c = "a") => ({ id: name, name, expired: false, digest: `sha256:${c.repeat(64)}` }), at = (list, more = {}) => world({ artifacts: { 1: list }, ...more }), ask = { artifacts: ["receipt"] };
  const good = await packet(at([a("receipt")]), ask); assert.deepEqual([good.artifacts.length, good.artifacts_missing, good.gaps.filter((g) => g.startsWith("artifact"))], [1, [], []]);
  const none = await packet(at([a("logs")]), ask); assert.deepEqual([none.artifacts_missing, none.gaps.includes("artifact_missing")], [["receipt"], true]);
  const cut = await packet(at([a("x"), a("y"), a("receipt")], { fault: (u) => (/artifacts.*page=2/.test(u) ? { status: 502 } : null) }), ask); assert.ok(cut.gaps.includes("artifacts_incomplete"));
  assert.deepEqual(invalidations(good, await snap(at([a("receipt", "b")]), ask), PLAN), ["artifacts_changed"]);
});

test("a blocked packet stays invalid", async () => {
  const w = world({ issue: { ...world().issue, state: "closed" } }), p = await packet(w); assert.equal(p.status, "blocked"); assert.ok(invalidations(p, await snap(w), PLAN).includes("packet_is_blocked"));
});

test("a recording made with conditional requests replays alone", async () => {
  const w = world({ pulls: [1, 2, 3].map((n) => pull(n)) }), plain = transport(w), tagged = async (req) => (req.headers["if-none-match"] === '"1"' ? { status: 304, headers: {}, body: "", at: AT } : (async () => { const r = await plain(req); return { ...r, headers: { ...r.headers, etag: '"1"' } }; })());
  const one = []; await collect(createClient({ repo: REPO, transport: recordingTransport(tagged, one) }), { issue: 7, required: CHECK });
  const cache = cacheFrom(JSON.parse(JSON.stringify(one))), two = []; const live = (await collect(createClient({ repo: REPO, transport: recordingTransport(tagged, two, cache), cache }), { issue: 7, required: CHECK })).snapshot;
  assert.equal(two.length, one.length); assert.ok(two.filter((e) => e.revalidated).length >= one.length - 1); assert.ok(two.every((e) => e.status === 200 && e.body));
  const replayed = (await collect(createClient({ repo: REPO, transport: replayTransport(JSON.parse(JSON.stringify(two))) }), { issue: 7, required: CHECK })).snapshot;
  assert.deepEqual(replayed.pulls, live.pulls); assert.deepEqual(replayed.ci, live.ci);
});

test("the CLI names what the caller did not say, and refuses a task list that is not one", async (t) => {
  const dir = tempDir(t), file = (name, v) => { const f = path.join(dir, name); writeFileSync(f, JSON.stringify(v)); return f; }, log = [];
  await collect(createClient({ repo: REPO, transport: recordingTransport(transport(world()), log) }), { issue: 7, required: CHECK });
  const req = file("request.json", { schema: "dsi.github-request.v1", repo: REPO, issue: 7, required: CHECK, scope: PLAN.scope, profile: PLAN.profile, budget: PLAN.budget, max_age_ms: PLAN.maxAgeMs });
  const cli = async (...args) => { let out = ""; const code = await main(["github", "packet", "--request", req, "--recording", file("log.json", log), "--at", PLAN.at, ...args], { out: (s) => { out += s; }, err: () => {} }); return { code, out }; };
  assert.deepEqual(JSON.parse((await cli()).out).gaps.filter((g) => g.endsWith("_unknown")), ["active_tasks_unknown", "ownership_unknown"]);
  assert.deepEqual(JSON.parse((await cli("--tasks", file("tasks.json", []))).out).gaps.filter((g) => g.endsWith("_unknown")), ["ownership_unknown"]);
  assert.notEqual((await cli("--tasks", file("bad.json", {}))).code, 0); assert.notEqual((await cli("--tasks", file("bad2.json", [{ state: "running" }]))).code, 0);
});

test("a comment cannot hide a secret by splitting it", () => {
  const key = `gh${"p_"}${"a".repeat(36)}`;
  for (const s of ["pass<!-- -->word=hunter22", "pass<!<!-- -->-- -->word=hunter22", `${key.slice(0, 2)}<!--x-->${key.slice(2)}`]) assert.doesNotMatch(sanitize(s).text, /hunter22|a{36}/, s);
  assert.equal(sanitize("before <!-- note --> after").text, "before  after"); assert.equal(sanitize("a <!<!-- -->-- b").truncated, true);
  const long = "<!".repeat(20000) + "-- x -->"; const t = performance.now(); sanitize(long, 65536); assert.ok(performance.now() - t < 2000);
});

test("a list that shifts while its pages load is incomplete", async () => {
  let first = 0; const rows = Array.from({ length: 5 }, (_, i) => ({ number: i + 1 })), url = `https://api.github.com/repos/${REPO}/pulls?per_page=2`;
  const serve = (closes) => async (req) => {
    const page = Number(new URL(req.url).searchParams.get("page") ?? 1); if (page === 1) first++;
    const now = closes && (page > 1 || first > 1) ? rows.slice(1) : rows, body = now.slice((page - 1) * 2, page * 2);
    return { status: 200, headers: page * 2 < now.length ? { link: `<${url}&page=${page + 1}>; rel="next"` } : {}, body, at: AT };
  };
  const steady = await createClient({ repo: REPO, transport: serve(false) }).list("/pulls?per_page=2"); assert.equal(steady.complete, true); assert.equal(steady.items.length, 5);
  first = 0; const shifted = await createClient({ repo: REPO, transport: serve(true) }).list("/pulls?per_page=2"); assert.equal(shifted.complete, false); assert.equal(shifted.reason, "list_changed_between_pages");
});

test("a run without a workflow path never matches and does not crash", async () => {
  const w = own(); w.runs = w.runs.map((r) => ({ ...r, path: null })); const { ci } = await snap(w, { pull: 5 }); assert.notEqual(ci.result, "passed");
});

test("more kinds of secrets and characters that split them are removed, and a visible comment is no silent cut", () => {
  const x = "A1b2C3d4E5f6G7h8", keys = [`glpat-${x}zz`, `npm_${x}${x}${x}`, `sk_live_${x}`, `xapp-1-${x}`, `ya29.${x}${x}`, `Bearer ${x}${x}`, `https://hooks.slack.com/services/T0/B0/${x}`];
  for (const k of keys) for (const split of ["", "\u034f", "\u3164", "\ufe0f", "\u200b"]) { const out = sanitize(`use ${k.slice(0, -4)}${split}${k.slice(-4)} now`); assert.ok(!out.text.includes(x.slice(0, 12)), `${k} ${out.text}`); }
  assert.equal(sanitize("the bearer of this letter is here").text, "the bearer of this letter is here");
  for (const text of ["Use `<!--` here. Fixes #7", "Use `<!--` and `-->`. Fixes #7", "a <!-- b\nFixes #7"]) assert.equal(sanitize(text).truncated, true, text);
  for (const text of ["a <!-- b --> c", "`code` <!-- b -->\n`x`", "plain"]) assert.equal(sanitize(text).truncated, false, text);
  const from = process.cpuUsage(); for (const part of ["`", "`<!--", "bearer ", "npm_", "glpat-", "sk-", "xapp-", "pypi-", "SG.", "\u200d", "\u200c", "<!--", "<a", "<a <!--", "`\n<!--", "\n ", "sk-a-1-", "pypi-a_", "](", "](a ", "](a \"", "](a (", "](a \\\"", "]:\n", "<a=\"", "<a =", "12345678:", "Basic ", "Mabc.", "password is "]) sanitize(part.repeat(20000), 65536); const { user, system } = process.cpuUsage(from); assert.ok(user + system < 1_500_000);
});

test("a packet is checked against the same pull request, and an unusual file name of a rival blocks the plan", async () => {
  const w = own(), good = await packet(w, { pull: 5 }); assert.deepEqual(invalidations(good, await snap(w), PLAN).includes("another_pull_request"), true); assert.deepEqual(invalidations(good, await snap(w, { pull: 5 }), PLAN), []);
  const rival = await packet(world({ pulls: [pull(9, { files: ["src/parser\\x.mjs"] })] })); assert.ok(rival.gaps.includes("changed_paths_incomplete")); assert.notEqual(rival.status, "ready");
  const heart = await packet(world({ pulls: [pull(9, { files: ["docs/\u2764\ufe0f.md"] })] })); assert.deepEqual([heart.conflicts, heart.gaps.includes("changed_paths_incomplete")], [[], false]);
});

test("a second list of secrets is removed, ordinary words stay, and a comment sign in any code form is no silent cut", () => {
  const x = "A1b2C3d4E5f6G7h8";
  for (const k of [`SG.${x}.${x}`, `hf_${x}${x}`, `pypi-${x}${x}`, `dop_v1_${x}${x}`, `whsec_${x}${x}`, `shpat_${x}${x}`, `GOCSPX-${x}`, `glrt-${x}`, `aws_secret_access_key = ${x}${x}`, `AccountKey=${x}${x}==`, `passphrase: ${x}`, `pwd=${x}`, `-----BEGIN PGP PRIVATE KEY BLOCK-----\n${x}\n`]) assert.ok(!sanitize(`use ${k} now`).text.includes(x), k);
  for (const k of ["The bearer responsibilities are listed", "See https://hooks.slack.com/docs now"]) assert.equal(sanitize(k).text, k);
  for (const k of ["```\n<!--\n```\nFixes #7\n<!-- b -->", "    <!--\nFixes #7 <!-- b -->", "``<!--`` Fixes #7 <!-- b -->", "\\<!-- Fixes #7 <!-- b -->"]) assert.equal(sanitize(k).truncated, true, k);
});

test("a comment sign in a link or an attribute is shown text, and words around a link are not", () => {
  // GitHub shows "Fixes #7" in each of these, because the sign belongs to the link or the tag.
  for (const k of ['[a](https://x.example "<!--") Fixes #7 -->', "[a](<x y> 'b <!--') Fixes #7 -->", "[a](x (<!--)) Fixes #7 -->", '[a]: https://x.example "<!--"\nFixes #7 -->', '[a]:\n  /x\n  "b <!--"\nFixes #7 -->', "[a](x<!--y) Fixes #7 -->", "[a]: x<!--y\nFixes #7 -->", '[a](x "b \\" <!--") Fixes #7 -->', '<a title="b > <!--">c</a> Fixes #7 -->']) assert.equal(sanitize(k).truncated, true, k);
  for (const k of ['[a](x "b") <!-- c --> d', "[a](x) <!-- c --> d", "[a](x)<!-- c -->", '[a]: x "b"\n<!-- c -->', "- [ ]: <!-- fill in -->", '<a title="b">c</a> <!-- d -->', "[a] (b <!-- c -->)"]) assert.equal(sanitize(k).truncated, false, k);
});

test("keys of chat services, basic credentials and a password in a sentence are removed", () => {
  const x = "A1b2C3d4E5f6G7h8", keys = [`123456789${":"}AA${x}${x}x`, `M${x}${x.slice(0, 7)}.${"Gh1jK2"}.${x}${x}`, `Basic ${Buffer.from(`user:${x}`).toString("base64")}`, `the password is ${x}`, `The API key is: ${x}`, `passphrase was "${x}"`];
  for (const k of keys) { const out = sanitize(`use ${k} now`).text; assert.ok(!out.includes(k.slice(-12, -1)), `${k} -> ${out}`); }
  for (const k of ["Basic authentication is required", "Basic configuration2026 works", "The password is required here", "The token is expired now", "at 12345678:30 it ended", "The secret is never written to a log", "Module.config.something"]) assert.equal(sanitize(k).text, k);
});

test("a queue belongs to the target branch of the pull request, and a failure that nobody listed is said", async () => {
  const q = (branch, parent) => { const r = run(2, { event: "merge_group", head_sha: SHA.queue, head_branch: `gh-readonly-queue/${branch}/pr-5-${SHA.base}`, conclusion: "success" }); return { ...own({ pulls: [mine({ base: { sha: SHA.next, ref: "release" } })] }, [{ run: r, jobs: [job(9, r, "Check", "success")] }]), parents: [parent, SHA.head], branches: { release: SHA.next } }; };
  const right = await packet(q("release", SHA.next), { pull: 5, queue: SHA.queue }), wrong = await packet(q("main", SHA.base), { pull: 5, queue: SHA.queue }); assert.deepEqual([right.queue_ci.result, wrong.queue_ci.result], ["passed", "incomplete"]);
  const r = run(1), z = run(2, { path: ".github/workflows/security.yml", conclusion: "failure" }), two = await packet(world({ runs: [r, z], jobs: { 1: [job(1, r, "Check", "success")], 2: [job(2, z, "Security", "failure")] } })); assert.deepEqual([two.ci.result, two.gaps.includes("check_failed_that_is_not_listed_as_required")], ["passed", true]);
});

test("ordinary file names and settings are no secrets", () => {
  for (const p of ["docs/pypi-trusted-publishing-setup-guide.md", `fixtures/${"a1".repeat(32)}.json`, "docs/sk-learn-contrib-notebook.md"]) assert.deepEqual(cleanPath(p), { path: p, altered: false });
  for (const k of ["pwd=/tmp/build", "access_key: string", "passphrase: required"]) assert.equal(sanitize(k).text, k);
  assert.equal(sanitize("````\n```\n<!--\n````\nFixes #7 <!-- b -->").truncated, true);
});

test("names in other scripts, emoji and ordinary words stay, and the same characters elsewhere do not", () => {
  for (const p of ["docs/pypi-setup-guide-2026-edition.md", "docs/sk-learn-1-5-migration-notes.md", "docs/xapp-listing-v2.md", "test/SG.NetworkInterfaceGroups.json", "docs/glpat-rotation-runbook-draft.md", "docs/xapp-directory-listing.md", "docs/\u{1f468}\u200d\u{1f469}\u200d\u{1f467}.md", "docs/\u{1f3f3}\ufe0f\u200d\u{1f308}.md", "docs/1\ufe0f\u20e3.md", "docs/\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645.md"]) assert.deepEqual(cleanPath(p), { path: p, altered: false }, p);
  for (const p of ["docs/a\u200db.md", "docs/a\u200cb.md", "docs/a\ufe0f.md", "docs/1\ufe0f.md"]) assert.equal(cleanPath(p).altered, true, JSON.stringify(p));
  for (const k of ["sk-1234-5678-9012-3456-7890", `glpat-${"a1b2".repeat(5)}`, `sk-learn-${"9".repeat(16)}`, "xapp-1-a012-345-abcdef"]) assert.ok(!sanitize(`x ${k} y`).text.includes(k), k);
  for (const k of [`SG.${"aB3".repeat(7)}.${"xY7".repeat(14)}`, `glpat-${"aBcd".repeat(5)}`, "xapp-1-A012-345-abcdef", `sk-${"aBcD".repeat(6)}`]) assert.ok(!sanitize(`x ${k} y`).text.includes(k), "a key without a digit is found too");
});

test("a comment sign that GitHub may show marks the text as cut, and an ordinary template comment does not", () => {
  for (const x of ["`a\n<!--` Fixes #7 <!-- b -->", '<a title="<!--">x</a> Fixes #7 <!-- b -->', "<https://x.example/<!--> Fixes #7 <!-- b -->"]) assert.equal(sanitize(x).truncated, true, x);
  // An arrow later in the text is enough to end what looks like a comment.
  for (const x of ['<img alt="<!--"> Fixes #7\n\nflow a --> b', "`a\n<!--` Fixes #7\n\nflow a --> b", "<https://x.example/<!--> Fixes #7, a --> b"]) assert.equal(sanitize(x).truncated, true, x);
  for (const x of ["A stray ` here\n\n<!-- b -->\n`x`", "a ` b\n<!-- c --> d", "a < b <!-- c --> d", "<b>x</b> <!-- c --> d"]) assert.equal(sanitize(x).truncated, false, x);
  const plain = sanitize("<!-- Say Fixes #1 -->\nFixes #7\n<!-- end -->"); assert.deepEqual([plain.text, plain.truncated], ["Fixes #7", false]);
});

test("a check that asks for other required checks does not confirm the plan", async () => {
  const r = run(1), w = world({ runs: [r], jobs: { 1: [job(1, r, "Check", "success"), job(2, r, "Lint", "success")] } }), good = await packet(w);
  assert.deepEqual(invalidations(good, await snap(w), PLAN), []);
  const other = await snap(w, { required: [{ name: "Lint", workflow: r.path }] }); assert.equal(other.ci.result, "passed"); assert.deepEqual(invalidations(good, other, PLAN), ["required_checks_changed"]);
});
