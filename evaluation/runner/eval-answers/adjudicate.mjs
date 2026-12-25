// Compares the third solutions with the expected answers of the public suite,
// and with the reference of every calculation family on new inputs. Agreement
// makes a shared slip less likely. It is work of an AI session, so it does not
// change `adjudication` in the manifest: that needs a person outside the work.
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import chain from "../../protocol/eval-answers/families/chain.mjs";
import engineering from "../../protocol/eval-answers/families/engineering.mjs";
import protocol from "../../protocol/eval-answers/families/protocol.mjs";
import quant from "../../protocol/eval-answers/families/quant.mjs";
import { runTrustedRepair } from "../../protocol/exec.mjs";
import { suite } from "../../protocol/suite.mjs";
import { canonicalJson, digest, seal, sha256Hex } from "../../../src/validation/kernel/canonical.mjs";
import { rng } from "../../../src/validation/kernel/prng.mjs";

export const SOLVER = fileURLToPath(new URL("./solver.py", import.meta.url));
const PATCHES = new URL("./repairs.v1.json", import.meta.url);
export const solverDigest = () => sha256Hex(readFileSync(SOLVER));
export function solveAll(tasks) {
  const r = spawnSync("python3", ["-I", SOLVER], { input: tasks.map((t) => `${JSON.stringify(t)}\n`).join(""), encoding: "utf8", maxBuffer: 1 << 28, timeout: 120_000 });
  if (r.status !== 0) throw new Error("solver_failed");
  return r.stdout.trim().split("\n").map((l) => JSON.parse(l));
}
const want = (e) => canonicalJson(typeof e.abstain === "string" ? { abstain: e.abstain } : { answer: e });

export async function adjudicate({ per_family = 100, seed = "adjudication/1", patches = JSON.parse(readFileSync(PATCHES, "utf8")).patches } = {}) {
  const { tasks, answers } = suite(), disputed = [], got = solveAll(tasks.tasks); let calculations = 0, repairs = 0;
  for (const [i, a] of answers.answers.entries()) {
    if (a.type === "json") { calculations++; if (want(a.expected) !== canonicalJson(got[i])) disputed.push(a.id); continue; }
    repairs++; const files = patches[a.id];
    if (!files || !(await runTrustedRepair({ files: tasks.tasks[i].input.files, imports: a.imports, f2p: a.f2p, p2p: a.p2p }, files)).resolved) disputed.push(a.id);
  }
  const rows = [...quant, ...chain, ...protocol, ...engineering].flatMap((f) => Array.from({ length: per_family }, (_, i) => { const input = f.make(rng(`${seed}:${f.family}:${i}`), i % Math.max(1, f.count)); return { family: f.family, input, expected: f.reference(structuredClone(input)) }; })), out = solveAll(rows);
  const families = [...new Set(rows.filter((r, i) => want(r.expected) !== canonicalJson(out[i])).map((r) => r.family))];
  return seal({ schema: "dsi.third-solution/1", solver_digest: solverDigest(), patches_digest: digest(patches), calculations, repairs, disputed, new_inputs: rows.length, disputed_families: families, human_adjudication: "pending" });
}
