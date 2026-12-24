// Runs the lifecycle's boundaries against the real code of open pull requests, at pinned commits.
//
//   node test/operations/interop.mjs
//
// It needs the commits in this repository's object store (git fetch origin). It is not part of `npm test`, because CI
// has a shallow checkout and a skipped test would look like a pass. It exits 1 on any difference that is not listed.
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { digest, sha256 } from "../../src/lib/canonical.mjs";
import { signDecision } from "../../src/operations/authority.mjs";
import { gate } from "../../src/operations/ci.mjs";
import { patchDigest } from "../../src/operations/workflow.mjs";
import { REPO, World } from "../../src/operations/evaluation/world.mjs";

export const PINS = Object.freeze({ 38: "29bf9bba", 40: "bc0f9497" });
const repo = fileURLToPath(new URL("../../", import.meta.url));
const root = mkdtempSync(path.join(tmpdir(), "dsi-operations-interop-"));
const out = { schema: "dsi.operations-interop.v1", pins: {}, checks: {}, known_gaps: [] };
let bad = 0;
const record = (name, cases, different) => { out.checks[name] = { cases, different }; bad += different; };
try {
  const load = {};
  for (const [n, short] of Object.entries(PINS)) {
    const sha = out.pins[n] = execFileSync("git", ["-C", repo, "rev-parse", "--verify", `${short}^{commit}`], { encoding: "utf8" }).trim();
    const dir = path.join(root, n); mkdirSync(dir);
    execFileSync("tar", ["-x", "-C", dir], { input: execFileSync("git", ["-C", repo, "archive", sha, "src", "contracts", "package.json", ...(n === "40" ? ["policy"] : [])], { maxBuffer: 1 << 28 }) });
    symlinkSync(path.join(repo, "node_modules"), path.join(dir, "node_modules"));
    load[n] = (f) => import(pathToFileURL(path.join(dir, f)));
  }

  // #38: does the gate accept exactly the raw runs that the connector calls passed?
  const { verdict } = await load[38]("src/connectors/github/verdict.mjs");
  let n = 0; const pick = (xs) => xs[parseInt(sha256(`interop ${n++}`).slice(0, 8), 16) % xs.length];
  const head = "a".repeat(40); const wf = ".github/workflows/ci.yml"; const required = [{ name: "Check", workflow: wf }, { name: "Isolation", workflow: wf }];
  let different = 0; let accepted = 0; const runs = 4000;
  for (let i = 0; i < runs; i++) {
    const list = Array.from({ length: pick([1, 1, 1, 2]) }, (_, r) => {
      const attempts = pick([1, 1, 2]); const at = pick([head, head, head, head, head, head, "b".repeat(40)]);
      const items = Array.from({ length: attempts }, (_, a) => required.filter(() => pick([1, 1, 1, 1, 1, 0])).map(({ name }) => ({ run_id: r + 1, head_sha: at, name, run_attempt: a + 1, status: pick(["completed", "completed", "completed", "completed", "completed", "completed", "in_progress"]), conclusion: pick(["success", "success", "success", "success", "success", "success", "success", "failure", "cancelled", "skipped", "timed_out", "neutral", "stale", "new_word"]) }))).flat();
      return { run: { id: r + 1, run_number: r + 1, run_attempt: attempts, head_sha: at, path: wf, event: pick(["pull_request", "pull_request", "pull_request", "pull_request", "push"]), status: "completed", conclusion: pick(["success", "failure", "cancelled"]) }, jobs: { items, complete: pick([true, true, true, true, true, true, true, false]) } };
    });
    const ci = verdict({ sha: head, event: "pull_request", required, runs: list, complete: true }); const g = gate(ci, { head, required });
    accepted += g.accepted; if (g.accepted !== (ci.result === "passed")) different += 1;
  }
  record("ci_gate_against_38", runs, different); out.checks.ci_gate_against_38.accepted = accepted;

  // #40: the same candidate has the same digest, and each side accepts the other's signatures.
  const { candidateDigest } = await load[40]("src/review/candidate.mjs"); const approval = await load[40]("policy/capabilities/approval.mjs");
  different = 0;
  for (let i = 0; i < 500; i++) {
    const files = Array.from({ length: pick([1, 2, 5]) }, (_, j) => { const gone = pick([0, 0, 0, 1]); return { path: `src/${pick(["a", "B", "z-1"])}${j}.mjs`, mode: gone ? null : pick(["100644", "100755"]), content: gone ? null : `text ${n} \u00e9` }; });
    const c = { repo: REPO, base_sha: head, files };
    if (candidateDigest(c) !== patchDigest({ repo: REPO, base_sha: head, files: files.map((f) => ({ path: f.path, mode: f.mode, digest: f.content === null ? null : sha256(f.content) })) })) different += 1;
  }
  record("patch_digest_against_40", 500, different);
  const w = new World({ id: "interop" }, 0); const subject = digest("subject"); const mine = w.approve("task", subject);
  const key = w.publicKey("owner.ola"); const ask = (e) => w.authority.verify(e, { kind: "human-approval", subject_kind: "task", subject, action: "resume", epoch: 1, now: w.clock.now() });
  const theirs = approval.signDecision(mine.decision, 1, w.privateKey("owner.ola"));
  record("signatures_against_40", 4, [ask(theirs) !== null, !approval.decisionSignatureValid(mine, key), digest(theirs) !== digest(mine), approval.decisionSignatureValid({ ...mine, epoch: 2 }, key)].filter(Boolean).length);
  // The broker of #40 also wants its own policy digest in the decision. The mock has none to give.
  const problem = approval.approvalProblem(mine, { principals: { "owner.ola": { kind: "human", approves: ["resume"], public_key: key } }, expected: { operation: "resume", actor: "engine.ops", subject_kind: "task", binding: subject }, epoch: 1, now: w.clock.now(), maxAgeMs: 86_400_000, policyDigest: digest("policy") });
  if (problem !== "approval_mismatch") bad += 1;
  const bound = signDecision({ ...mine.decision, policy_digest: digest("policy") }, 1, w.privateKey("owner.ola"));
  if (approval.approvalProblem(bound, { principals: { "owner.ola": { kind: "human", approves: ["resume"], public_key: key } }, expected: { operation: "resume", actor: "engine.ops", subject_kind: "task", binding: subject }, epoch: 1, now: w.clock.now(), maxAgeMs: 86_400_000, policyDigest: digest("policy") }) !== null) bad += 1;
  out.known_gaps.push("The broker of #40 requires its policy digest in an approval. The simulated person leaves it empty. With the digest, #40 accepts the approval.");
  console.log(JSON.stringify({ ...out, unexplained: bad }, null, 1));
  process.exitCode = bad ? 1 : 0;
} finally { rmSync(root, { recursive: true, force: true }); }
