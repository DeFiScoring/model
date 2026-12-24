// Reads CI results for one exact commit and explains the first failure that means something.
// Input is the verdict shape of the GitHub connector (#38) plus log text. Logs are untrusted: nothing in them is
// executed or followed, and their text does not leave this module except as a scrubbed test name and a checked path.
import { compare, digest, sha256 } from "../lib/canonical.mjs";
import { RERUNNABLE, REVISABLE } from "./states.mjs";

export const KINDS = Object.freeze(["unit_test", "integration_test", "build", "dependency", "type", "lint", "missing_check", "canceled", "flaky", "environment", "stale_commit", "timeout", "incomplete_artifact", "unknown"]);
const key = (c) => `${c.workflow}\0${c.name}`;

/**
 * Accepts CI only when every required check passed on this head. It does not trust the summary field of the verdict.
 * A skipped, canceled, missing, pending, stale or unknown check never counts as passed.
 */
export function gate(ci, { head, required }) {
  const reasons = new Set();
  if (!ci || typeof ci !== "object" || !Array.isArray(ci.checks)) return { accepted: false, pending: false, sha: head, reasons: ["no_result"], checks: [], mixed: [] };
  if (ci.sha !== head) reasons.add("result_for_another_commit");
  if (ci.event !== "pull_request") reasons.add("result_for_another_event");
  for (const g of ci.gaps ?? ["gaps_unknown"]) reasons.add(`gap_${g}`);
  if (!required.length) reasons.add("required_checks_unknown");
  const checks = required.map((r) => {
    const hits = ci.checks.filter((c) => key(c) === key(r));
    const state = hits.length === 1 ? hits[0].state : hits.length ? "ambiguous" : "missing";
    if (state !== "passed") reasons.add(`check_${state}`);
    return { name: r.name, workflow: r.workflow, state, attempt: hits[0]?.attempt ?? null, run_id: hits[0]?.run_id ?? null };
  });
  const still = checks.some((c) => c.state === "pending" || c.state === "missing");
  return { accepted: reasons.size === 0, pending: ci.sha === head && still && !checks.some((c) => !["pending", "missing", "passed"].includes(c.state)), sha: head, reasons: [...reasons].sort(compare), checks, mixed: [...(ci.mixed_outcomes ?? [])].sort(compare) };
}

const STAMP = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?/;
const ANSI = /\u001b(?:\[[0-?]*[ -/]*[@-~]|\][^\u0007\u001b]*(?:\u0007|\u001b\\)?)/g;
/** Passed tests, warnings, and lines that only repeat that something else failed. They are never the cause. */
const NOISE = /^(?:##\[error\])?(?:Error: )?(?:Process completed with exit code \d+|npm (?:ERR!|error)(?: (?:code (?:ELIFECYCLE|1)|errno \d+|A complete log|Lifecycle script|command |path |signal ).*| Test failed.*)?$|\d+ subtests? failed|.*subtestsFailed)|^\s*(?:ok \d+\b|[✔✓√] |# Subtest: |PASS(?:ED)?\b|npm (?:WARN|warn)\b|##\[(?:warning|notice|debug)\]|\[PASS\])|^\s*# (?:fail|tests|pass|cancelled|skipped|todo|suites|duration_ms)\b/;
const P = String.raw`((?:[\w@.+-]+/)*[\w@.+-]+\.[A-Za-z]{1,5})`;
const at = (m, file, line, test = null) => ({ path: m[file] ?? null, line: line && m[line] ? Number(m[line]) : null, test });
// Order matters only within one line: the first rule that matches a line names it. The earliest matching line wins.
const RULES = [
  // First, because the name of a test can contain any word, also the message of another rule.
  ["test", "tap", /^\s*not ok \d+ - (.+?)\s*$/, (m) => ({ path: null, line: null, test: m[1] })],
  ["test", "spec", /^\s*✖ (.+?) \([\d.]+ms\)\s*$/, (m) => ({ path: null, line: null, test: m[1] })],
  ["timeout", "job_time_limit", /has exceeded the maximum execution time|The (?:job|operation) (?:was canceled because it )?exceeded the (?:time|execution) limit/i],
  ["environment", "runner_lost", /The runner has received a shutdown signal|lost communication with the server|The hosted runner .* (?:lost|encountered)/i],
  ["environment", "disk_or_memory", /\bENOSPC\b|No space left on device|\bENOMEM\b|JavaScript heap out of memory|Killed process \d+|oom-kill/i],
  ["environment", "network", /\b(?:ENOTFOUND|EAI_AGAIN|ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENETUNREACH)\b|Could not resolve host|TLS handshake timeout|\bHTTP(?:\/\d(?:\.\d)?)? (?:502|503|504)\b|returned error: 50[234]\b|\b50[234] (?:Bad Gateway|Service Unavailable|Gateway Time-?out)/i],
  ["incomplete_artifact", "artifact", /Unable to download artifact|Artifact not found|No files were found with the provided path|artifact.*(?:digest|checksum).*mismatch/i],
  ["dependency", "lock_out_of_date", /`npm ci` can only install packages when|lock file.*(?:out of (?:date|sync)|not up to date)|Missing: .+ from lock file/i],
  ["dependency", "version_conflict", /\bERESOLVE\b|\bETARGET\b|No matching version found|\bEBADENGINE\b|Unsupported engine|ResolutionImpossible|conflicting dependencies/i],
  ["type", "typescript", new RegExp(`^${P}[(:](\\d+)[,:]\\d+\\)?(?: -|:) error TS\\d+`), (m) => at(m, 1, 2)],
  ["type", "python", new RegExp(`^${P}:(\\d+)(?::\\d+)?: error: .+\\[[a-z-]+\\]$`), (m) => at(m, 1, 2)],
  ["build", "bundler", /✘ \[ERROR\]|^(?:Module not found|ERROR in )|Could not resolve ["'][^"']+["']|Rollup failed to resolve/i],
  ["build", "syntax", /^(?:Uncaught )?SyntaxError\b|error: (?:cannot find symbol|expected)|Compiler run failed/],
  ["build", "missing_module", /ERR_MODULE_NOT_FOUND|Cannot find (?:module|package) '/],
  // Without a duration it may be a test or the error of a tool, so the rules above come first.
  ["test", "spec", /^\s*✖ (.+?)\s*$/, (m) => ({ path: null, line: null, test: m[1] })],
  ["test", "pytest", new RegExp(`^FAILED ${P}::([^\\s]+)`), (m) => at(m, 1, null, m[2])],
  ["test", "runner_file", new RegExp(`^\\s*(?:FAIL|❯)\\s+${P}(?: > (.+))?`), (m) => at(m, 1, null, m[2] ?? null)],
  ["test", "forge", /^\[FAIL[.:](?:.*?)\] (\w+)\(/, (m) => ({ path: null, line: null, test: m[1] })],
];
const MACHINE = RULES.filter(([g]) => g === "environment" || g === "incomplete_artifact");
/** An assertion quotes values. A value that looks like a network error is not one. */
const COMPARED = /\bexpected\b.*\b(?:but|got|received|actual|to (?:be|equal|match))\b/i;
const ESLINT_FILE = new RegExp(`^(?:/\\S*?/)?${P}$`);
const ESLINT_ROW = /^\s+(\d+):\d+\s+error\s+\S/; const ESLINT_RULE = /\s{2}[\w@/-]+$/;
const LOCATION = new RegExp(`(?:location: '|\\bat (?:.*\\()?|file://)(?:/[^\\s'():]*?/)?((?:src|test|tests|lib|app|functions|packages|scripts|evaluation|policy|ops|benchmarks)/[\\w@./+-]+\\.[a-z]{1,5}):(\\d+)`);
const INTEGRATION = /(?:^|[/_.-])(?:integration|e2e|end-to-end|contract-tests?)(?:[/_.-]|$)/i;

const NAMED = String.raw`(?:pass(?:word|wd|phrase|code)?|pwd?|secret|token|credential|key|auth(?:orization)?|session|cookie)s?`;
const VALUE = String.raw`(?:(?:bearer|basic|token)\s+)?(?:"[^"]*"?|'[^']*'?|\S+)`;
/** name=value, name: value, name is value, name "value", --name value, bearer value */
const SECRET = new RegExp(String.raw`[\w-]*${NAMED}["']?(?:\s*[:=]\s*|\s+is\s+|\s+(?=["']))${VALUE}|--[\w-]*${NAMED}\s+${VALUE}|\bbearer\s+\S+`, "gi");
/** Whoever wrote the test wrote its name. What looks like a secret, link or address is cut. A secret without any sign of being one stays. */
export const scrub = (s) => [...String(s).normalize("NFC").replace(/\p{Cf}/gu, "").replace(/[^\p{L}\p{N}\p{P}\p{S} ]/gu, " ").replace(SECRET, "[cut]").replace(/\S*(?::\/\/|@)\S*/g, "[cut]").replace(/[A-Za-z0-9_+/=-]{20,}/g, "[cut]").replace(/\s+/g, " ").trim()].slice(0, 160).join("");
const normal = (s) => s.replace(/0x[0-9a-f]+|\d+/gi, "#").trim().slice(0, 300);

/** Finds the earliest line that means something. `tree` limits the paths that may be reported. */
export function firstFailure(text, { tree = [], check = "" } = {}) {
  const known = new Set(tree);
  const lines = String(text).slice(0, 8_000_000).split("\n").map((l) => l.replace(ANSI, "").replace(STAMP, "").replace(/\r$/, "").slice(0, 2000));
  const path = (p) => (p && (known.has(p) ? p : tree.find((t) => p.endsWith(`/${t}`))) || null);
  const found = [];
  let file = null;
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (NOISE.test(l)) continue;
    const f = ESLINT_FILE.exec(l);
    if (f) { file = f[1]; continue; }
    const row = ESLINT_ROW.exec(l);
    if (row && file && ESLINT_RULE.test(l)) { found.push({ i, group: "lint", rule: "eslint", path: file, line: Number(row[1]), test: null }); continue; }
    if (!l.trim()) file = null;
    const plain = l.replace(/^##\[error\](?:Error: )?/, "");
    for (const [group, rule, re, pick] of RULES) {
      const m = re.exec(plain);
      if (!m) continue;
      // TAP marks an expected failure on the same line. It is not one.
      if (group === "test" && /# (?:TODO|SKIP)\b/i.test(l)) break;
      found.push({ i, group, rule, ...(pick ? pick(m) : { path: null, line: null, test: null }) });
      break;
    }
  }
  if (!found.length) return null;
  const top = found[0];
  // A test failure is printed before its location and message. Look at its own block only.
  const next = found.find((x) => x.i > top.i && x.group === "test")?.i ?? lines.length;
  const block = lines.slice(top.i, Math.min(next, top.i + 60));
  const loc = top.path ? null : block.map((l) => LOCATION.exec(l)).find((m) => m && path(m[1]));
  const where = path(top.path) ?? (loc ? path(loc[1]) : null);
  // An error inside the block of a failed test can show that the machine, not the code, was at fault.
  const inside = top.group === "test" ? MACHINE.find(([, , re]) => block.slice(1).some((l) => !NOISE.test(l) && !/^\s*(?:expected|actual)\s*:|^\s*[+-]\s+(?:[\w$]+:\s*)?['"\d{[]/.test(l) && !COMPARED.test(l) && re.test(l)))?.[0] ?? null : null;
  const messages = found.filter((x) => x.group === "test").map((x) => { const b = lines.slice(x.i, x.i + 12).find((l) => /^\s*(?:error|message): /.test(l)); return b ? normal(b) : null; }).filter(Boolean);
  const same = messages.length >= 3 && new Set(messages).size === 1;
  const group = top.group === "test" ? (INTEGRATION.test(where ?? "") || INTEGRATION.test(check) ? "integration_test" : "unit_test") : top.group;
  return {
    kind: group, rule: top.rule, log_line: top.i + 1, path: where, line: where ? (top.path ? top.line : loc ? Number(loc[2]) : null) : null, test: top.test ? scrub(top.test) : null,
    fingerprint: digest({ kind: group, rule: top.rule, path: where, test: top.test ? normal(scrub(top.test)) : null }), excerpt_digest: sha256(block.join("\n")),
    other_kinds: [...new Set(found.map((x) => (x.group === "test" ? "test" : x.group)))].filter((g) => g !== top.group).sort(compare), failures: found.filter((x) => x.group === top.group).length, inside, same_message: same,
  };
}

const NPM = { unit_test: ["npm", "test"], integration_test: ["npm", "test"], build: ["npm", "run", "build"], type: ["npm", "run", "typecheck"], lint: ["npm", "run", "lint"], dependency: ["npm", "ci", "--ignore-scripts"] };
/** A proposal only. The command comes from this table, never from the log, and a path is used only if the tree has it. */
function reproduction(kind, f, head) {
  if (!NPM[kind] && kind !== "flaky") return { possible: false, reason: kind === "unknown" ? "cause_unknown" : "not_caused_by_the_commit", revision: head };
  const file = f?.path && /\.test\.mjs$/.test(f.path) ? f.path : null;
  const argv = file ? ["node", "--import", "./test/support/no-network.mjs", "--test", file] : NPM[kind] ?? ["npm", "test"];
  return {
    possible: true, revision: head, argv, runs: kind === "flaky" ? 10 : 3, timeout_ms: 300_000, network: "denied", workspace: "disposable",
    expect: kind === "flaky" ? "both outcomes in ten runs. Ten equal results do not prove that it is stable" : "the same failure in every run. If it passes, the cause is not the commit alone",
  };
}

/**
 * @param logs [{ check, workflow, text }] of the failed checks
 * @param ci the raw verdict, for the states and the outcomes of earlier attempts
 */
export function analyze({ ci, gate: g, logs = [], tree = [], waited = false }) {
  const missing = new Set();
  const done = (kind, confidence, extra = {}) => {
    const { first = null, check = null, alternatives = [] } = extra;
    return {
      schema: "dsi.ci-analysis.v1", kind, confidence, head: g.sha, check: check && { name: check.name, workflow: check.workflow, state: check.state, attempt: check.attempt }, first_failure: first,
      alternatives: [...new Set(alternatives)].filter((k) => k !== kind).sort(compare), missing_evidence: [...missing].sort(compare),
      // GitHub does not rerun a job that is still running, and stopping one is not an operation that DSI has.
      next: check?.state === "pending" ? "person" : RERUNNABLE.includes(kind) ? "rerun_once" : REVISABLE.includes(kind) ? "new_candidate" : "person", reproduction: reproduction(kind, first, g.sha),
    };
  };
  if (g.accepted) return done("unknown", "low");
  if (!ci || ci.sha !== g.sha) return done("stale_commit", "high");
  const by = (s) => g.checks.find((c) => c.state === s);
  const bad = by("failed");
  if (!bad) {
    if (by("stale")) return done("stale_commit", "high", { check: by("stale") });
    if (by("cancelled")) {
      const c = by("cancelled");
      const f = firstFailure(logs.find((l) => l.check === c.name && l.workflow === c.workflow)?.text ?? "", { tree });
      // GitHub reports a job that ran out of time as canceled. Only its message tells the two apart.
      return f?.kind === "timeout" ? done("timeout", "high", { check: c, first: f }) : done("canceled", f ? "medium" : "high", { check: c, first: f, alternatives: f ? [f.kind] : [] });
    }
    if (by("skipped")) return done("missing_check", "high", { check: by("skipped") });
    if (by("pending")) return waited ? done("timeout", "low", { check: by("pending"), alternatives: ["environment", "missing_check"] }) : done("unknown", "low", { check: by("pending") });
    if (by("missing")) return done("missing_check", "high", { check: by("missing") });
    missing.add("complete_check_list");
    return done("unknown", "low", { check: g.checks.find((c) => c.state !== "passed") ?? null });
  }
  const log = logs.find((l) => l.check === bad.name && l.workflow === bad.workflow);
  if (!log?.text) { missing.add("job_log"); return done("unknown", "low", { check: bad, alternatives: ["unit_test", "environment"] }); }
  const f = firstFailure(log.text, { tree, check: bad.name });
  if (!f) { missing.add("recognizable_error"); return done("unknown", "low", { check: bad }); }
  if (!f.path && ["unit_test", "integration_test", "type", "lint"].includes(f.kind)) missing.add("file_of_the_failure");
  if (g.mixed.includes(bad.name)) return done("flaky", "medium", { check: bad, first: f, alternatives: [f.kind, "environment"] });
  if (f.inside) return done(f.inside, "medium", { check: bad, first: f, alternatives: [f.kind] });
  // Many tests with one identical message usually share one cause outside the tests, often the machine.
  if (f.same_message) { missing.add("cause_shared_by_all_failures"); return done(f.kind, "low", { check: bad, first: f, alternatives: ["environment"] }); }
  return done(f.kind, f.other_kinds.length || missing.size ? "medium" : "high", { check: bad, first: f, alternatives: f.other_kinds.map((k) => (k === "test" ? "unit_test" : k)) });
}
