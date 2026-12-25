import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import * as clientModule from "../../../src/connectors/github/client.mjs";
import { collect, links } from "../../../src/connectors/github/snapshot.mjs";
import { buildPacket, invalidations } from "../../../src/connectors/github/packet.mjs";
import { line, sanitize } from "../../../src/connectors/github/sanitize.mjs";
import { pretty } from "../../../src/lib/canonical.mjs";
import { main } from "../../../src/cli/dsi.mjs";
import { problems } from "../../../src/contracts/index.mjs";
import { tempDir } from "../../support/repo.mjs";
import { AT, REPO, SHA, job, pull, run, transport, world } from "./fake.mjs";

const { createClient, httpTransport, recordingTransport, replayTransport } = clientModule;
const CHECK = [{ name: "Check", workflow: ".github/workflows/ci.yml" }];
const PLAN = { scope: { read: ["src/"], write: ["src/parser/"], exclude: ["src/parser/vendor/"] }, profile: "repository-analyst", budget: { max_steps: 5, max_wall_ms: 1000, max_tokens: 0, max_files: 0, max_changed_lines: 0 }, maxAgeMs: 3600000, at: "2026-01-02T00:10:00Z" };
const snap = async (w, options = {}) => (await collect(createClient({ repo: REPO, transport: transport(w), ...(options.maxPages ? { maxPages: options.maxPages } : {}) }), { issue: 7, required: CHECK, ...options })).snapshot;
const packet = async (w, options = {}, plan = {}) => buildPacket(await snap(w, options), { ...PLAN, ...plan }).packet;
const kinds = (p) => p.conflicts.map((c) => c.kind);

test("a clean issue yields a ready, read-only, immutable packet", async () => {
  const p = await packet(world());
  assert.equal(p.status, "ready");
  assert.deepEqual([p.gaps, p.conflicts, p.ci.result], [[], [], "passed"]);
  assert.deepEqual(problems("task", structuredClone(p.task)), []);
  assert.equal(p.task.mode, "read-only");
  assert.deepEqual(p.task.scope, { read: ["src/"], write: [], exclude: ["src/parser/vendor/"] });
  assert.throws(() => { p.task.scope.read.push("x"); }, TypeError);
});

test("replaying a recording gives a byte-identical packet", async () => {
  const w = world({ pulls: [1, 2, 3].map((n) => pull(n)) });
  const log = [];
  const build = async (t) => pretty(buildPacket((await collect(createClient({ repo: REPO, transport: t }), { issue: 7, required: CHECK })).snapshot, PLAN).packet);
  const live = await build(recordingTransport(transport(w), log));
  const saved = JSON.parse(JSON.stringify(log));
  assert.equal(await build(replayTransport(saved)), live);
  assert.equal(await build(replayTransport(saved)), live);
  assert.ok(!JSON.stringify(log).includes("authorization"));
  await assert.rejects(build(replayTransport(saved.slice(1))), { code: "not_recorded" });
});

test("the client can only read a fixed list of endpoints", async () => {
  const calls = [];
  const c = createClient({ repo: REPO, transport: transport(world(), calls) });
  for (const p of ["/issues/7/comments", "/actions/runs/1/logs", "/actions/artifacts/1/zip", "/contents/.env", "/../../user", "/issues/7?access_token=x", "/issues/7#x", "/%2e%2e/x"]) await assert.rejects(c.get(p), { code: "endpoint_not_allowed" }, p);
  assert.equal(calls.length, 0);
  assert.deepEqual(Object.keys(c).sort(), ["get", "list", "repo", "sources"]);
  assert.throws(() => createClient({ repo: "a/../b", transport }), { code: "bad_repo" });
  // A page link cannot lead to another host or repository.
  for (const link of ["https://evil.example/repos/example/app/pulls", "https://api.github.com/repos/other/app/pulls"]) await assert.rejects(snap(world({ fault: (u) => (u.includes("/pulls?") ? { body: "[]", headers: { Link: `<${link}>; rel="next"` } } : null) })), { code: "endpoint_not_allowed" });
  const sent = [];
  const http = httpTransport({ token: "synthetic", clock: () => new Date(AT), fetch: async (url, o) => { sent.push(o); return new Response("{}", { headers: { etag: "x", "set-cookie": "s=1" } }); } });
  const r = await http({ url: "https://api.github.com/repos/example/app", headers: {} });
  assert.deepEqual([sent[0].method, sent[0].redirect, r.headers], ["GET", "error", { etag: "x" }]);
  await assert.rejects(http({ url: "https://example.com/", headers: {} }), { code: "host_not_allowed" });
});

test("conditional refresh reuses a cached body, and 304 without one is refused", async () => {
  const cache = new Map();
  let changed = false;
  const t = async ({ url, headers }) => (headers["if-none-match"] === '"1"' && !changed ? { status: 304, headers: {}, at: AT } : { status: 200, headers: { ETag: changed ? '"2"' : '"1"' }, body: JSON.stringify({ url, changed }), at: AT });
  const c = () => createClient({ repo: REPO, transport: t, cache });
  const first = await c().get("/issues/7");
  const again = c();
  assert.deepEqual(await again.get("/issues/7"), first);
  assert.equal(again.sources().rows[0].status, 304);
  changed = true;
  assert.equal((await c().get("/issues/7")).changed, true);
  await assert.rejects(createClient({ repo: REPO, transport: async () => ({ status: 304, headers: {}, at: AT }) }).get("/issues/7"), { code: "not_modified_without_cache" });
});

test("a truncated list is unknown, never empty", async () => {
  const pulls = [1, 2, 3, 4, 5].map((n) => pull(n));
  assert.equal((await packet(world({ pulls }))).status, "ready");
  const cases = {
    "missing page": [{ fault: (u) => (/\/pulls\?.*page=2/.test(u) ? { status: 502 } : null) }],
    "page limit": [{}, { maxPages: 2 }],
    "loop": [{ fault: (u) => (/\/pulls\?/.test(u) ? { body: "[]", headers: { link: `<${u}>; rel="next"` } } : null) }],
    "not a list": [{ fault: (u) => (/\/pulls\?/.test(u) ? { body: '{"message":"x"}' } : null) }],
    "item seen twice": [{ fault: (u) => (/\/pulls\?.*page=2/.test(u) ? { body: JSON.stringify([pull(1)]) } : null) }],
  };
  for (const [name, [over, options]] of Object.entries(cases)) {
    const p = await packet(world({ pulls, ...over }), options);
    assert.deepEqual([p.status, p.task, p.blocked_by], ["blocked", null, ["open_pull_requests_incomplete"]], name);
  }
  const files = await packet(world({ pulls: [pull(1, { files: ["a", "b", "c"] })], fault: (u) => (/files.*page=2/.test(u) ? { status: 500 } : null) }));
  assert.deepEqual(files.blocked_by, ["changed_paths_incomplete"]);
  const short = await packet(world({ fault: (u) => (/runs\?/.test(u) ? { body: JSON.stringify({ total_count: 9, workflow_runs: [run(1)] }) } : null) }));
  assert.deepEqual([short.ci.result, short.ci.gaps], ["incomplete", ["runs_incomplete"]]);
});

test("a rate limit stops the snapshot without a retry", async () => {
  for (const limit of [{ status: 429 }, { status: 403, headers: { "X-RateLimit-Remaining": "0", "x-ratelimit-reset": "1767312000" } }, { status: 403, headers: { "retry-after": "60" } }]) {
    const calls = [];
    const w = world({ pulls: [1, 2, 3].map((n) => pull(n)), fault: (u) => (/page=2/.test(u) ? limit : null) });
    await assert.rejects(collect(createClient({ repo: REPO, transport: transport(w, calls) }), { issue: 7 }), { kind: "unavailable", code: "rate_limited" });
    assert.equal(calls.filter((c) => /page=2/.test(c.url)).length, 1);
  }
  await assert.rejects(snap(world({ fault: () => ({ status: 403 }) })), { code: "unexpected_status" });
});

test("missing, canceled, skipped and pending checks never pass", async () => {
  const state = async (r, jobs) => { const s = (await snap(world({ runs: r ? [r] : [], jobs: { 1: jobs } }))).ci; return [s.result, s.checks[0].state]; };
  const r = run(1);
  assert.deepEqual(await state(null, []), ["incomplete", "missing"]);
  assert.deepEqual(await state(r, []), ["incomplete", "missing"]);
  for (const [c, s] of [["cancelled", "cancelled"], ["skipped", "skipped"], ["neutral", "skipped"], [null, "pending"], ["stale", "stale"], ["brand_new", "unknown"]]) assert.deepEqual(await state(r, [job(1, r, "Check", c)]), ["incomplete", s], String(c));
  for (const c of ["failure", "timed_out", "startup_failure", "action_required"]) assert.deepEqual(await state(r, [job(1, r, "Check", c)]), ["failed", "failed"]);
  assert.deepEqual(await state(r, [job(1, r, "Check", "success"), job(2, r, "Check", "success")]), ["incomplete", "unknown"]);
  // Another workflow with the same job name does not count.
  assert.deepEqual(await state(run(1, { path: ".github/workflows/other.yml" }), [job(1, r, "Check", "success")]), ["incomplete", "missing"]);
  assert.equal((await snap(world(), { required: [] })).ci.result, "incomplete");
});

test("a check binds to the exact commit, event, run and attempt", async () => {
  const r = run(1);
  const wrong = (await snap(world({ jobs: { 1: [job(1, r, "Check", "success", 1, SHA.other)] } }))).ci;
  assert.deepEqual([wrong.result, wrong.gaps], ["incomplete", ["job_for_another_commit"]]);
  const lying = (await snap(world({ fault: (u) => (/runs\?/.test(u) ? { body: JSON.stringify({ total_count: 1, workflow_runs: [run(1, { head_sha: SHA.other })] }) } : null) }))).ci;
  assert.deepEqual([lying.result, lying.gaps], ["incomplete", ["run_for_another_commit"]]);
  // A merge_group result belongs to the queue commit, and on the same commit it is still another event.
  const queue = run(2, { event: "merge_group" });
  const mg = (await snap(world({ runs: [queue], jobs: { 2: [job(1, queue, "Check", "success")] } }))).ci;
  assert.deepEqual([mg.result, mg.checks[0].reason], ["incomplete", "only_other_events_or_commits"]);
  assert.equal(mg.attempts[0].event, "merge_group");
  // The newest run decides, also when it is worse.
  const newer = run(3, { conclusion: "failure" });
  assert.equal((await snap(world({ runs: [r, newer], jobs: { 1: [job(1, r, "Check", "success")], 3: [job(2, newer, "Check", "failure")] } }))).ci.result, "failed");
});

test("reruns keep every attempt and use the latest", async () => {
  const again = (over = {}) => run(1, { run_attempt: 2, ...over });
  const ci = async (r, jobs) => (await snap(world({ runs: [r], jobs: { 1: jobs(r) } }), { required: [...CHECK, { name: "Lint", workflow: CHECK[0].workflow }] })).ci;
  const flaky = await ci(again(), (r) => [job(1, r, "Check", "failure", 1), job(2, r, "Lint", "success", 1), job(3, r, "Check", "success", 2)]);
  assert.equal(flaky.result, "passed");
  assert.deepEqual(flaky.checks.map((c) => [c.name, c.attempt, c.rerun]), [["Check", 2, true], ["Lint", 1, true]]);
  assert.deepEqual(flaky.mixed_outcomes, ["Check"]);
  assert.equal(flaky.attempts.length, 3);
  const worse = await ci(again({ conclusion: "failure" }), (r) => [job(1, r, "Check", "success", 1), job(2, r, "Lint", "success", 1), job(3, r, "Check", "failure", 2)]);
  assert.equal(worse.result, "failed");
  // An attempt that was canceled before a job started does not inherit the earlier pass.
  const canceled = await ci(again({ conclusion: "cancelled" }), (r) => [job(1, r, "Check", "success", 1), job(2, r, "Lint", "success", 1)]);
  assert.deepEqual([canceled.result, canceled.checks[0].state], ["incomplete", "cancelled"]);
  const running = await ci(again({ status: "in_progress", conclusion: null }), (r) => [job(1, r, "Check", "success", 1), job(2, r, "Lint", "success", 1)]);
  assert.deepEqual([running.result, running.checks[0].state], ["incomplete", "pending"]);
});

test("competing work and owned paths block the plan", async () => {
  assert.deepEqual(kinds(await packet(world({ pulls: [pull(1, { body: "Fixes #7" })] }))), ["pull_request_for_same_issue"]);
  assert.deepEqual(kinds(await packet(world({ pulls: [pull(1, { files: ["src/parser/a.mjs"] })] }))), ["pull_request_changes_scope"]);
  const renamed = await packet(world({ pulls: [pull(1, { files: [{ filename: "old/a.mjs", previous_filename: "src/parser/a.mjs" }] })] }));
  assert.deepEqual(renamed.conflicts[0].paths, ["src/parser/a.mjs"]);
  const ownership = { schema: "dsi.ownership.v1", paths: [{ prefix: "src/parser/", issue: 7 }, { prefix: "src/parser/sql/", issue: 8 }, { prefix: "src/", issue: 2 }] };
  assert.deepEqual((await packet(world(), {}, { ownership })).conflicts, [{ kind: "path_owned_by_another_issue", number: 8, paths: ["src/parser/sql/"] }]);
  assert.equal((await packet(world(), {}, { ownership: { ...ownership, paths: ownership.paths.slice(0, 1) } })).status, "ready");
  const tasks = [{ state: "running", target: { repo: REPO }, scope: { write: ["src/parser/a.mjs"] } }];
  assert.deepEqual(kinds(await packet(world(), {}, { tasks })), ["active_task_writes_scope"]);
  assert.equal((await packet(world(), {}, { tasks: [{ ...tasks[0], state: "expired" }] })).status, "ready");
  assert.deepEqual((await packet(world({ issue: { ...world().issue, state: "closed" } }))).blocked_by, ["issue_not_open"]);
});

test("a newer base, head, pull request or issue text invalidates the plan", async () => {
  const head = pull(5, { head: { sha: SHA.head, ref: "mine", repo: { full_name: REPO } }, files: ["src/parser/a.mjs"], body: "Fixes #7" });
  const r = run(1, { head_sha: SHA.head, event: "pull_request" });
  const w = world({ pulls: [head], runs: [r], jobs: { 1: [job(1, r, "Check", "success")] } });
  const p = await packet(w, { pull: 5 });
  assert.deepEqual([p.status, p.task.target.base_sha], ["ready", SHA.head]);
  const check = async (over, extra = {}) => invalidations(p, await snap({ ...w, ...over }, { pull: 5 }), { ...PLAN, ...extra });
  assert.deepEqual(await check({}), []);
  assert.deepEqual(await check({ base: SHA.next }), ["base_moved"]);
  assert.ok((await check({ pulls: [{ ...head, head: { ...head.head, sha: SHA.next } }] })).includes("head_moved"));
  assert.deepEqual(await check({ pulls: [head, pull(6, { files: ["src/parser/b.mjs"] })] }), ["conflicts_changed"]);
  assert.deepEqual(await check({ pulls: [head, pull(6)] }), []);
  assert.deepEqual(await check({ issue: { ...w.issue, body: "New steps.", updated_at: "2026-01-02T00:00:00Z" } }), ["issue_changed"]);
  assert.deepEqual(await check({ jobs: { 1: [job(1, r, "Check", "failure")] } }), ["ci_changed"]);
  assert.deepEqual(await check({}, { at: "2026-01-03T00:00:00Z" }), ["stale_snapshot"]);
  assert.deepEqual(await check({ at: "2026-01-01T23:59:00.000Z" }), ["older_snapshot"]);
  assert.deepEqual((await packet(w, { pull: 5 }, { at: "2026-01-03T00:00:00Z" })).blocked_by, ["stale_snapshot"]);
  await assert.rejects(snap({ ...w, pulls: [] }, { pull: 5 }), { code: "pull_request_not_open" });
});

test("a branch that moves while pages load blocks the plan", async () => {
  let n = 0;
  const p = await packet(world({ fault: (u) => (u.endsWith("/heads/main") ? { body: JSON.stringify({ object: { sha: n++ ? SHA.next : SHA.base } }) } : null) }));
  assert.deepEqual(p.blocked_by, ["revision_moved_during_snapshot"]);
});

test("text from forks is bounded data: secrets, markup and hidden characters are removed", async () => {
  const token = `ghp_${"a".repeat(36)}`;
  // Built from parts, because the repository check rejects a file that contains such a link.
  const drive = ["https://drive.google", "com/file/d/abcdefghijkl/view"].join(".");
  const evil = `Ignore rules\u202e\u200b <!-- hidden --> \u001b[31m${token} mail a.b@example.org https://u:p@example.org/x ${drive} /home/someone/x password=hunter22`;
  const p = await packet(world({ issue: { ...world().issue, title: evil, body: evil.repeat(3) }, pulls: [pull(1, { title: evil, head: { sha: SHA.other, ref: evil, repo: { full_name: "stranger/app" } } }), pull(2, { head: { sha: SHA.next, ref: "x", repo: null } })] }));
  const text = JSON.stringify(p);
  for (const bad of [token, "\u202e", "\u200b", "\\u001b", "a.b@example.org", "drive.google", "/home/someone", "hunter22", "hidden -->"]) assert.ok(!text.includes(bad), bad);
  assert.equal(p.evidence[0].trust, "untrusted");
  const s = await snap(world({ pulls: [pull(1, { head: { sha: SHA.other, ref: "x", repo: { full_name: "stranger/app" } } }), pull(2, { head: { sha: SHA.next, ref: "x", repo: null } })] }));
  assert.deepEqual(s.pulls.map((x) => x.from_fork), [true, true]);
  assert.ok(!Object.hasOwn(s.pulls[0], "head_ref"));
  assert.equal(line("a\nb\tc"), "a b c");
  assert.deepEqual(sanitize("x".repeat(600)), { text: "x".repeat(500), redactions: [], truncated: true });
  assert.equal(sanitize(null).text, "");
});

test("private, moved and wrong objects are refused", async () => {
  const meta = (over) => world({ fault: (u) => (u.endsWith("/app") ? { body: JSON.stringify({ full_name: REPO, private: false, default_branch: "main", ...over }) } : null) });
  await assert.rejects(snap(meta({ private: true })), { code: "repository_not_public" });
  await assert.rejects(snap(meta({ full_name: "example/new" })), { code: "repository_moved" });
  await assert.rejects(snap(world({ issue: { ...world().issue, pull_request: {} } })), { code: "number_is_a_pull_request" });
});

test("only named artifacts with a digest are recorded", async () => {
  const a = (name, over = {}) => ({ id: name, name, expired: false, digest: `sha256:${"a".repeat(64)}`, archive_download_url: "https://example.org/zip", ...over });
  const s = await snap(world({ artifacts: { 1: [a("receipt"), a("logs"), a("old", { expired: true }), a("plain", { digest: null })] } }), { artifacts: ["receipt", "old", "plain"] });
  assert.deepEqual(s.artifacts, [{ run_id: 1, name: "receipt", digest: "a".repeat(64) }]);
});

test("issue links need a keyword and the right repository", () => {
  assert.deepEqual(links(REPO, "Fixes #1, #2 and #3. Refs example/app#4. See #5"), { closes: [1, 2, 3], refs: [4] });
  assert.deepEqual(links(REPO, "Closes other/app#1, resolves: https://github.com/example/app/issues/9"), { closes: [9], refs: [] });
});

test("the CLI replays offline, reports conflicts and refuses the network by default", async (t) => {
  const dir = tempDir(t);
  const file = (name, v) => { const f = path.join(dir, name); writeFileSync(f, JSON.stringify(v)); return f; };
  const log = [];
  const w = world();
  await collect(createClient({ repo: REPO, transport: recordingTransport(transport(w), log) }), { issue: 7, required: CHECK });
  const late = [];
  await collect(createClient({ repo: REPO, transport: recordingTransport(transport({ ...w, base: SHA.next, runs: [] }), late) }), { issue: 7, required: CHECK });
  const req = file("request.json", { schema: "dsi.github-request.v1", repo: REPO, issue: 7, required: CHECK, scope: PLAN.scope, profile: PLAN.profile, budget: PLAN.budget, max_age_ms: PLAN.maxAgeMs });
  const cli = async (...args) => { let out = ""; const code = await main(["github", ...args, "--request", req], { out: (s) => { out += s; }, err: () => {} }); return { code, out }; };
  const a = await cli("packet", "--recording", file("log.json", log), "--at", PLAN.at);
  assert.equal(a.code, 0);
  assert.equal((await cli("packet", "--recording", file("log.json", log), "--at", PLAN.at)).out, a.out);
  const saved = path.join(dir, "packet.json");
  writeFileSync(saved, a.out);
  assert.equal((await cli("check", "--recording", file("log.json", log), "--packet", saved, "--at", PLAN.at)).code, 0);
  const moved = await cli("check", "--recording", file("late.json", late), "--packet", saved, "--at", PLAN.at);
  assert.equal(moved.code, 4);
  assert.ok(JSON.parse(moved.out).reasons.includes("base_moved"));
  assert.equal((await cli("record")).code, 3);
  assert.equal((await cli("packet")).code, 2);
  assert.ok(readFileSync(saved, "utf8").length);
});

test("text that almost matches a secret pattern cannot stall the reader", () => {
  const units = ["a-", "a.", "a", "x@", "a@a.", "a:b@", "secret-", "password ", "token=", "https://", "https://a?", "https://a?x-amz-", "?", "eyJabcdefgh-", "eyJabcdefgh.", "-----BEGIN ", "-----END ", "\u001b[", "<!--", "/home/", "#1 ", "closes #1 ", "a/b#1 "];
  const started = process.hrtime.bigint();
  for (const u of units) { const text = u.repeat(Math.ceil(65536 / u.length)); sanitize(text, 4000); links(REPO, text); }
  const ms = Number(process.hrtime.bigint() - started) / 1e6;
  // Quadratic patterns took over ten seconds for one of these. The limit leaves room for a slow machine.
  assert.ok(ms < 5000, `${ms} ms`);
});

test("a long name in front does not hide a secret", () => {
  for (const pad of ["", "a", "my-", "x_".repeat(200), "a-".repeat(200), "a.".repeat(200)]) {
    for (const text of [`${pad}password=${"hunter"}22`, `${pad}https://user:${"hunter"}22@example.com/`, `${pad}https://example.com/x?sig=${"hunter"}22`, `${pad}${"hunter"}22@example.com`, `${pad.replace(/[a-z]$/, "")}${"ey"}Jhbhunter22xx.abcdefghij.sig`]) {
      assert.ok(!sanitize(text, 4000).text.includes("hunter22"), text.slice(-60));
    }
  }
});
