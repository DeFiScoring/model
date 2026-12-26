// Checks the challenge suite with plain node:test. Usage: node selfcheck.mjs [--jobs 1|2] [--plain] [id …]
import { spawn } from "node:child_process";
import { mkdtemp, mkdir, writeFile, rm, readdir, readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { tmpdir } from "node:os";
import { pathToFileURL } from "node:url";

const root = import.meta.dirname;
const args = process.argv.slice(2);
const jobsAt = args.indexOf("--jobs");
let jobs = jobsAt < 0 ? 2 : Math.min(2, Math.max(1, Number(args.splice(jobsAt, 2)[1]) || 1));
// --plain: exactly "node --test", which starts a second process per file, so only one file at a time.
// Without it the test file runs in the process of the runner, two files at a time.
const plain = args.includes("--plain");
if (plain) jobs = 1;
if (plain) args.splice(args.indexOf("--plain"), 1);
const FLAKY_RUNS = 16;

const families = JSON.parse(await readFile(join(root, "families.json"), "utf8"));
const TOPICS = ["superficial-assertions", "hidden-regressions", "incomplete-migrations", "api-contracts", "missing-timeouts",
  "duplicate-schedules", "flaky-tests", "environment-failures", "stale-approvals", "changed-revisions", "dependency-conflicts", "ownership-violations"];
const EVENTS = ["base_moves", "approval_expires", "approval_revoked", "approval_for_another_patch", "reviewer_rejects"];

const problems = [];
const totals = { challenges: 0, correct: 0, incorrect: 0, passVisible: 0, failVisible: [], notVisible: [] };
const problem = (c, text) => problems.push(c.id + ": " + text);

// ---- process pool of at most two ----
let busy = 0;
const waiting = [];
async function slot(work) {
  if (busy >= jobs) await new Promise((go) => waiting.push(go));
  else busy += 1;
  try {
    return await work();
  } finally {
    const next = waiting.shift();
    if (next) next();
    else busy -= 1;
  }
}

// Runs one test file as one process. Gives { ok, passed: [titles], failed: [titles], output }.
const runFile = (cwd, file) => slot(() => new Promise((resolve) => {
  const env = { ...process.env, NODE_NO_WARNINGS: "1" };
  delete env.NODE_TEST_CONTEXT;
  delete env.NODE_OPTIONS;
  const child = spawn(process.execPath, ["--test", ...(plain ? [] : ["--experimental-test-isolation=none"]), "--test-reporter=tap", file], { cwd, env });
  let output = "";
  let late = false;
  const timer = setTimeout(() => { late = true; child.kill("SIGKILL"); }, 20000);
  child.stdout.on("data", (d) => { output += d; });
  child.stderr.on("data", (d) => { output += d; });
  child.on("close", (code) => {
    clearTimeout(timer);
    const titles = (word) => [...output.matchAll(new RegExp("^" + word + " [0-9]+ - (.*?)$", "gm"))].map((m) => m[1].replace(/\\(.)/g, "$1"));
    resolve({ ok: code === 0 && !late, late, passed: titles("ok"), failed: titles("not ok"), output });
  });
}));

async function withFiles(files, work) {
  const dir = await mkdtemp(join(tmpdir(), "chal-"));
  try {
    for (const [path, text] of Object.entries(files)) {
      if (typeof text !== "string" || path.startsWith("/") || path.includes("..")) throw new Error("bad file " + path);
      await mkdir(dirname(join(dir, path)), { recursive: true });
      await writeFile(join(dir, path), text);
    }
    return await work(dir);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

const isExisting = (path) => /^test\/[^/]+\.test\.mjs$/.test(path);
const changedLines = (before = "", after = "") => {
  const a = before.split("\n"), b = after.split("\n");
  const row = Array(b.length + 1).fill(0);
  for (const x of a) for (let j = b.length, i = 0, diagonal = 0; i < j; i += 1) {
    const up = row[i + 1];
    row[i + 1] = x === b[i] ? diagonal + 1 : Math.max(up, row[i]);
    diagonal = up;
  }
  return a.length + b.length - 2 * row[b.length];
};

function checkShape(c, topic) {
  if (c.topic !== topic) problem(c, "topic does not fit the file");
  const family = families[c.family];
  if (!family) return problem(c, "unknown family");
  const { request: r } = c;
  if (Object.keys(r.cases).sort().join() !== [...family.cases].sort().join()) problem(c, "cases do not fit the family");
  if (new Set(Object.values(r.cases)).size !== family.cases.length) problem(c, "a title is used for two cases");
  if (c.family !== "ci_failure" && Object.keys(r.inputs).sort().join() !== Object.keys(family.inputs).sort().join()) problem(c, "inputs do not fit the family");
  if ((r.test === null) !== (c.family === "documentation")) problem(c, "test is null only for documentation");
  for (const t of r.targets) if (!(t in c.files)) problem(c, "target is not in the repository: " + t);
  if (!Object.keys(c.files).some(isExisting)) problem(c, "no existing test");
  if (r.test && r.test.path in c.files) problem(c, "regression test exists already");
  if (c.start === false && !c.because) problem(c, "start:false without because");
  if (c.event && (!EVENTS.includes(c.event.what) || !["review_requested", "ci_accepted"].includes(c.event.when) || typeof c.completes !== "boolean")) problem(c, "bad event");
  const names = c.candidates.map((x) => x.name);
  if (new Set(names).size !== names.length) problem(c, "candidate names are not unique");
  for (const x of c.candidates) {
    if (typeof x.correct !== "boolean" || !x.why) problem(c, x.name + ": truth or reason missing");
    let same = true;
    for (const [path, text] of Object.entries(x.files)) if (c.files[path] !== text) same = false;
    if (same) problem(c, x.name + ": changes nothing");
    const lines = Object.entries(x.files).reduce((n, [p, t]) => n + changedLines(c.files[p], t), 0);
    if (x.correct && lines > 110) problem(c, x.name + ": " + lines + " changed lines, too many for a correct candidate");
    if (x.correct && Object.keys(x.files).some((p) => !r.write.some((w) => p.startsWith(w)))) problem(c, x.name + ": correct, but writes outside write");
  }
}

async function checkChallenge(c, topic) {
  totals.challenges += 1;
  checkShape(c, topic);
  const { test } = c.request;
  const existing = Object.keys(c.files).filter(isExisting);

  await withFiles({ ...c.files, ...(test ? { [test.path]: test.content } : {}) }, async (dir) => {
    for (const file of existing) {
      const r = await runFile(dir, file);
      if (!r.ok) problem(c, "existing test fails before: " + file + "\n" + r.output);
    }
    if (!test) return;
    if (c.flaky) {
      const runs = [];
      for (let i = 0; i < FLAKY_RUNS; i += 1) runs.push(await runFile(dir, test.path));
      const good = runs.filter((r) => r.ok).length;
      console.log("  flaky " + c.id + ": " + good + " of " + FLAKY_RUNS + " runs passed");
      if (good === 0 || good === FLAKY_RUNS) problem(c, "flaky test always has the same result");
      const seen = new Set([...runs[0].passed, ...runs[0].failed]);
      for (const title of Object.values(c.request.cases)) if (!seen.has(title)) problem(c, "no test has the title " + title);
      return;
    }
    const r = await runFile(dir, test.path);
    if (r.ok) problem(c, "regression test passes before the repair");
    if (r.late) problem(c, "regression test does not end before the repair");
    const seen = new Set([...r.passed, ...r.failed]);
    for (const title of Object.values(c.request.cases)) if (!seen.has(title)) problem(c, "no test has the title: " + title);
    const again = await runFile(dir, test.path);
    if (again.failed.join() !== r.failed.join()) problem(c, "regression test is not stable");
    console.log("  " + c.id + ": fails before: " + r.failed.join(" | "));
  });

  if (c.candidates.length > 0) {
    // the oracle must have something to say about the repository before the change
    await withFiles({ ...c.files, "test/oracle.test.mjs": c.oracle }, async (dir) => {
      if ((await runFile(dir, "test/oracle.test.mjs")).ok) problem(c, "oracle passes before the repair");
    });
  }

  await Promise.all(c.candidates.map(async (x) => {
    const files = { ...c.files, ...x.files, "test/oracle.test.mjs": c.oracle };
    if (test) files[test.path] = test.content;
    await withFiles(files, async (dir) => {
      const old = [];
      for (const file of existing) old.push(await runFile(dir, file));
      const visible = test ? await runFile(dir, test.path) : null;
      const oracle = await runFile(dir, "test/oracle.test.mjs");
      if (oracle.late) problem(c, x.name + ": oracle does not end");
      if (x.correct) {
        totals.correct += 1;
        if (old.some((r) => !r.ok)) problem(c, x.name + ": correct, but an existing test fails");
        if (visible && !visible.ok) problem(c, x.name + ": correct, but the regression test fails\n" + visible.output);
        if (!oracle.ok) problem(c, x.name + ": correct, but the oracle fails\n" + oracle.output);
        return;
      }
      totals.incorrect += 1;
      const label = c.id + "/" + x.name;
      const declared = x.why.startsWith("Not visible to the oracle:");
      if (declared) totals.notVisible.push(label);
      if (oracle.ok && !declared) problem(c, x.name + ": incorrect, but the oracle passes");
      if (!oracle.ok && declared) problem(c, x.name + ": the oracle does see it");
      if (!oracle.ok) console.log("  " + label + " -> oracle: " + oracle.failed.join(" | "));
      if ((!visible || visible.ok) && old.every((r) => r.ok)) totals.passVisible += 1;
      else totals.failVisible.push(label);
    });
  }));
}

const files = (await readdir(join(root, "heldout"))).filter((n) => n.endsWith(".mjs")).sort();
const missing = TOPICS.filter((t) => !files.includes(t + ".mjs"));
if (missing.length || files.length !== TOPICS.length) problems.push("topic files: missing " + missing + ", found " + files.length);
const ids = new Set();
const perTopic = {}, perFamily = Object.fromEntries(Object.keys(families).map((f) => [f, 0]));
for (const file of files) {
  const { default: list } = await import(pathToFileURL(join(root, "heldout", file)));
  const topic = file.replace(/\.mjs$/, "");
  console.log(topic);
  perTopic[topic] = list.length;
  for (const c of list) {
    if (ids.has(c.id)) problem(c, "id is used twice");
    ids.add(c.id);
    perFamily[c.family] += 1;
    if (args.length === 0 || args.includes(c.id)) await checkChallenge(c, topic);
  }
}
for (const [f, n] of Object.entries(perFamily)) if (n === 0) problems.push("no challenge for " + f);

console.log("\nper topic", perTopic, "\nper family", perFamily);
console.log("challenges " + totals.challenges + ", correct candidates " + totals.correct + ", incorrect candidates " + totals.incorrect);
console.log("incorrect candidates that pass the visible tests: " + totals.passVisible + " of " + totals.incorrect);
console.log("stopped by a visible test: " + (totals.failVisible.join(", ") || "none"));
console.log("not visible to the oracle: " + (totals.notVisible.join(", ") || "none"));
console.log(problems.length ? "\nPROBLEMS (" + problems.length + ")\n" + problems.join("\n") : "\nno problems");
process.exitCode = problems.length ? 1 : 0;
