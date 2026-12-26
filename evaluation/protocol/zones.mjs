// Six classes of data that must not mix, and an audit of who can read what.
//
// The audit asks the real path rules of the index, intake, planning and
// question commands, and then scans every file that they let through. It cannot
// see a private store; for private cases it reports `not_auditable_here`.
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { createGitEvidence } from "../../src/assistant/evidence.mjs";
import { compare, digest, seal } from "../../src/validation/kernel/canonical.mjs";
import { compilePolicy } from "../../src/index/policy.mjs";
import { evaluationPath } from "../../src/intake/kit.mjs";
import { excluded as planningExcluded } from "../../src/planning/repository.mjs";
import { features, resemblance, scan } from "./contamination.mjs";

const NONE = Object.freeze([]);
/** readers: which use may read the class. `regression` runs a system on the public cases; it never returns the answer to it. */
export const ZONES = Object.freeze({
  "public-development": { where: "evaluation/protocol/benchmark/", readers: ["regression"], counts_for: "regression only, never blind evidence" },
  "calibration": { where: "private store of the evaluator, not present", readers: ["calibration"], counts_for: "thresholds; a case used here leaves the evaluation set" },
  "private-evaluation": { where: "store of the custodian; this repository has opaque commitments only", readers: ["evaluator"], counts_for: "qualification, once" },
  "verified-experience": { where: "DSI_HOME memory store", readers: ["retrieval"], counts_for: "nothing; refused when it comes from a case" },
  "retrieval-context": { where: "code index and signed research release", readers: ["retrieval"], counts_for: "nothing" },
  "expected-results": { where: "any eval-answers directory, or the custodian", readers: ["evaluator"], counts_for: "scoring after a run is sealed" },
});
export const USES = Object.freeze(["retrieval", "training", "regression", "calibration", "evaluator"]);
/** Fails closed for an unknown class or use. Training may read none of them without a rights decision (#33). */
export const mayRead = (use, zone) => USES.includes(use) && use !== "training" && (Object.hasOwn(ZONES, zone) ? ZONES[zone].readers : NONE).includes(use);

/** The class of a repository path, or null for ordinary source. */
export function zoneOf(path) {
  if (/(?:^|\/)eval-answers\//i.test(path) || /(?:^|\/)answer-key[^/]*$/i.test(path)) return "expected-results";
  if (/(?:^|\/)(?:heldout|held-out|holdout|blind)\//i.test(path) || /^tools\/intel\/(?:bench|replay\/data)\//i.test(path)) return "private-evaluation"; // the second pattern is the website's own evaluation set
  return /^(?:test\/)?evaluation\//i.test(path) ? "public-development" : null;
}

const policy = compilePolicy(), entry = (path) => ({ path, validPath: true, mode: "100644", type: "blob", bytes: 1 });
/**
 * What `dsi ask --path` really serves: a temporary repository gets one invented
 * file at each path, and the real search is asked for it. A measurement, because
 * that command has no exported rule to call.
 */
export function askServes(paths) {
  const dir = mkdtempSync(join(tmpdir(), "dsi-ask-probe-")), git = (...a) => execFileSync("git", ["-C", dir, "-c", "user.name=probe", "-c", "user.email=probe@example.invalid", "-c", "commit.gpgsign=false", ...a], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  try {
    git("init", "-q"); for (const p of paths) { mkdirSync(dirname(join(dir, p)), { recursive: true }); writeFileSync(join(dir, p), "The expected answer is synthetic forty two.\n"); }
    git("add", "-f", "."); git("commit", "-qm", "probe"); const revision = git("rev-parse", "HEAD");
    return new Set(paths.filter((p) => createGitEvidence({ clone: dir, repo: "probe/probe", scope: [p], now: "2026-01-01T00:00:00Z" }).search({ question: "expected answer", revision }).items.some((i) => i.evidence.citations.some((c) => c.path === p))));
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
/** Every rule that keeps evaluation paths out of model context. Each one calls the reader's own code, so a gap closes here when it is closed there. */
export const READERS = Object.freeze({
  "code-index": (p) => policy.excluded(entry(p)) === null,
  "knowledge-and-memory": (p) => !evaluationPath(p),
  "planning": (p) => !planningExcluded(p),
  "ask-path-search": Object.assign((p) => askServes([p]).has(p), { batch: askServes }),
});

/** Evaluation paths that a reader lets through. paths: every path of the revision. probes: spellings to try as well. */
export const PROBES = Object.freeze(["evaluation/protocol/benchmark/tasks.v1.json", "test/evaluation/runner/runner.test.mjs", "docs/eval-answers/a.md", "src/x/Heldout/case.json", "x/blind/y.md", "x/answer-key.json"]);
export function auditReaders(paths, readers = READERS) {
  const mine = [...new Set([...paths, ...PROBES])].filter((p) => zoneOf(p) !== null).sort(compare);
  return Object.fromEntries(Object.entries(readers).map(([name, reads]) => { const served = reads.batch?.(mine), open = mine.filter((p) => (served ? served.has(p) : reads(p))); return [name, { checked: mine.length, readable: open.length, zones: [...new Set(open.map(zoneOf))].sort(compare), examples: open.slice(0, 3) }]; }));
}

/** Files that ordinary retrieval can serve, scanned for tasks, answers and markers. files: [{ path, text }] */
export function auditContent(files, { cases, answers, readers = READERS }) {
  const open = files.filter((f) => ["code-index", "knowledge-and-memory", "planning"].some((r) => readers[r](f.path)) && f.text.trim());
  const s = scan({ cases, answers, corpora: open.map((f) => ({ id: f.path, text: f.text })) });
  return { scanned_files: open.length, clean: s.clean, findings: s.findings, scan_digest: s.digest };
}

/** Pairs of cases in one class that resemble each other. They are siblings: one family, not two proofs. */
export function hiddenSiblings(cases) {
  const f = cases.map((c) => ({ c, f: features(c) })), out = [];
  for (let i = 0; i < f.length; i++) for (let j = i + 1; j < f.length; j++) { const a = f[i], b = f[j]; if (a.c.family === b.c.family) continue; const codes = resemblance(a.f, b.f).map((x) => x[0]); if (codes.length) out.push({ a: a.c.id, b: b.c.id, codes }); }
  return out;
}

export function exposureReport({ revision, files, cases, answers }) {
  const readers = auditReaders(files.map((f) => f.path)), content = auditContent(files, { cases, answers }), siblings = hiddenSiblings(cases);
  const open = Object.entries(readers).filter(([, r]) => r.readable).map(([k]) => `reader_without_exclusion:${k}`);
  return seal({ schema: "dsi.exposure-report/1", revision, paths_digest: digest(files.map((f) => f.path).sort(compare)), readers, content, hidden_siblings: siblings, private_cases: "not_auditable_here", problems: [...open, ...(content.clean ? [] : ["evaluation_text_in_corpus"]), ...(siblings.length ? ["families_not_independent"] : [])] });
}
