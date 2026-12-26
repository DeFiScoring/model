// Names a failure in a way that survives line moves, and decides whether it is a code failure at all.
import { compare, digest } from "../lib/canonical.mjs";

const TESTISH = /(?:^|\/)(?:test|tests|fixtures|__tests__)\/|\.(?:test|spec)\.[cm]?js$/;

/** Repository frames of a stack: [{ path, line, name }]. */
export function frames(stack) {
  return (stack ?? "").split("\n").flatMap((l) => {
    const m = /^\s+at (?:async )?(?:(?:new )?([\w$.<>]+)(?: \[as [^\]]+\])? \()?((?!node:)[^\s():][^():]*):(\d+):\d+\)?$/.exec(l);
    return m && !m[2].startsWith("/") && !m[2].includes("node_modules/") ? [{ path: m[2], line: Number(m[3]), name: m[1] ?? null }] : [];
  });
}

/** Removes what changes between two runs of the same failure: addresses, times, long numbers and digests. */
export const normalize = (text) => (text ?? "").replace(/\u001b\[[\d;]*m/g, "").replace(/\b\d{4}-\d\d-\d\dT[\d:.]+Z?\b/g, "<time>").replace(/\b(?:0x)?[0-9a-f]{12,}\b/gi, "<hex>").replace(/\b\d{4,}\b/g, "<n>").replace(/:\d+:\d+/g, ":<pos>").replace(/[ \t]+/g, " ").trim().slice(0, 1200);

export function signatureOf(file, t) {
  const top = frames(t.error?.stack).find((f) => !TESTISH.test(f.path));
  const s = { file, test: t.name, error: t.error?.name ?? null, code: t.error?.code ?? null, message: normalize(t.error?.message), at: top ? `${top.path}#${top.name ?? ""}` : null };
  return { ...s, digest: digest(s) };
}

/** Signatures of every failing test in some runs, by digest. A test that only wraps failing subtests is left out. */
export function failuresOf(runs) {
  const out = [];
  for (const r of runs) for (const t of r.tests) if (t.state === "failed" && t.error?.kind !== "subtestsFailed") out.push(signatureOf(r.file, t));
  return out.sort((a, b) => compare(a.digest, b.digest));
}

const ENVIRONMENT = new Set(["ECONNREFUSED", "ECONNRESET", "ENOTFOUND", "EAI_AGAIN", "ENETUNREACH", "EHOSTUNREACH", "ETIMEDOUT", "EADDRINUSE", "EPIPE", "ENOSPC", "EDQUOT", "EIO", "EROFS", "EACCES", "EPERM", "EMFILE", "ENOMEM", "CERT_HAS_EXPIRED", "UND_ERR_CONNECT_TIMEOUT", "ERR_ACCESS_DENIED", "ERR_NETWORK_BLOCKED"]);

/** A system error comes from Node itself. An error with the same code that a test makes on purpose starts in a file of the repository. */
const firstFrame = (stack) => /^\s+at .*$/m.exec(stack ?? "")?.[0] ?? "";
const fromSystem = (s, runs) => runs.some((r) => r.tests.some((t) => t.name === s.test && [t.error, ...(t.error?.causes ?? [])].some((e) => ENVIRONMENT.has(e?.code) && !frames(firstFrame(e.stack)).length)));

/** Why a test file gave no result at all: something is not installed, or a file of the repository is missing or cannot be read. */
function brokenBy(run) {
  const err = run.stderr ?? "", own = /Cannot find module '([^'\n]+)'/.exec(err)?.[1], at = /^(?:file:\/\/)?([^\s:]+):\d+$/m.exec(err)?.[1] ?? null;
  if (/ERR_MODULE_NOT_FOUND|Cannot find (?:package|module)/.test(err)) return own && !own.startsWith("/") && !own.includes("node_modules/") && /[./]/.test(own) ? [TESTISH.test(own) ? "test_or_fixture" : "broken_code", "own_module_missing"] : ["environment", "module_not_found"];
  if (/^SyntaxError: The requested module .* does not provide an export/m.test(err)) return ["broken_code", "export_missing"];
  if (/^SyntaxError\b/m.test(err)) return [at && TESTISH.test(at) ? "test_or_fixture" : "broken_code", "syntax_error"];
  return ["environment", run.reason];
}

/** CI evidence that cannot stand for this commit. Shape: the `ci` part of a GitHub packet (#15). */
export function ciProblem(ci, base) {
  if (!ci) return null;
  if (ci.sha !== base) return "wrong_revision";
  if (ci.result === "failed") return null;
  if (ci.checks.some((c) => c.state === "cancelled")) return "canceled_workflow";
  return ci.result === "passed" ? "ci_did_not_fail" : "ci_result_unknown";
}

/**
 * Classifies repeated runs of one test file on the unchanged base.
 * Only `code` may lead to a patch. Every other class is an explained stop.
 */
export function classify({ runs, ci = null }) {
  const evidence = runs.map((r) => ({ file: r.file, state: r.state, reason: r.reason, output_digest: r.output_digest }));
  const say = (kind, reason, signatures = []) => ({ kind, reason, signatures, evidence });
  if (runs.length < 3) return say("unknown", "too_few_repeats");
  if (runs.every((r) => r.state === "broken")) {
    const why = runs.map(brokenBy);
    return why.every((w) => digest(w) === digest(why[0])) ? say(...why[0]) : say("environment", runs[0].reason);
  }
  const sets = runs.map((r) => failuresOf([r]));
  const keys = sets.map((s) => digest(s.map((x) => x.digest)));
  if (new Set(keys).size > 1 || new Set(runs.map((r) => r.state)).size > 1) return say("flaky", "results_differ_between_runs", [...new Map(sets.flat().map((s) => [s.digest, s])).values()]);
  if (runs[0].state === "passed") return say(ci?.result === "failed" ? "environment" : "none", ci?.result === "failed" ? "not_reproduced" : "no_failure");
  const all = sets[0];
  if (ci?.mixed_outcomes?.length) return say("flaky", "ci_passed_and_failed_on_this_commit", all);
  const real = all.filter((s) => !fromSystem(s, runs));
  if (!real.length) return say("environment", "system_error", all);
  // An error thrown inside the test or its fixture, before product code gave an answer, is not a product defect.
  // A test that never gets its answer is different: it waited for product code, in every run and until its own limit.
  const late = new Set(runs[0].tests.filter((t) => t.error?.kind === "testTimeoutFailure").map((t) => t.name));
  const product = real.filter((s) => s.code === "ERR_ASSERTION" || s.at !== null || late.has(s.test));
  if (!product.length) return say("test_or_fixture", "error_outside_product_code", all);
  return say("code", "same_failure_every_run", product);
}
