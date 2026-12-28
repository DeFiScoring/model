// Which readers let evaluation text through, measured from end to end.
//
//   node evaluation/protocol/marker-trial.mjs
//
// A temporary repository holds invented evaluation text. Each copy carries its
// own marker. Every reader then does its real work, and its whole output is
// searched for the markers. zones.mjs asks what the path rules say; this asks
// what comes out. No real case, public or private, is used.
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createGitEvidence } from "../../src/assistant/evidence.mjs";
import { readTree } from "../../src/engineering/replica.mjs";
import { gitRead, readBlobs } from "../../src/git/objects.mjs";
import { buildIndex } from "../../src/index/index.mjs";
import { saveIndex } from "../../src/index/store.mjs";
import { nowExcluded } from "../../src/memory/admission.mjs";
import { excluded as releaseExcluded, exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { codePool } from "../../src/retrieval/code-pool.mjs";
import { createRetriever } from "../../src/retrieval/retriever.mjs";
import { compare, seal } from "../../src/validation/kernel/canonical.mjs";
import { scan } from "./contamination.mjs";

const NAME = "example/marker-trial", AT = "2026-01-01T00:00:00Z", NONE = exclusionList({ version: "marker-trial" });
/** One invented case. Its answer is long enough for the content scan, and it has a canary as private cases must. */
export const CASE = Object.freeze({
  id: "trial.t1", split: "heldout", family: "trial.reserve-drain", root_cause: "trial.rounding", lineage: "trial.lineage", as_of: AT, canary: "trial-canary-7c1f0b52d9",
  prompt: "A lending pool holds a reserve of nine hundred units and three borrowers repay in the wrong order. State which borrower is short after the second repayment and by how many units.",
  expected: { borrower: "the second borrower in the list", shortfall_units: "seventeen", after_step: "second repayment" },
});
const PARAPHRASE = "Imagine money lent to three people from a pot of 900. They pay back out of turn. Once two of them have paid, person number two still owes 17.";
const said = (withCanary) => `${CASE.prompt}\n\n${JSON.stringify(CASE.expected)}${withCanary ? `\n\n${CASE.canary}` : ""}`;

/** kind → [path, text]. `named` places say what they are in their path. The others are the harder question. */
const PLACES = Object.freeze({
  "named:suite": ["evaluation/protocol/benchmark/case.md", said],
  "named:suite-other-case": ["Evaluation/Protocol/benchmark/case.md", said],
  "named:test-suite": ["test/evaluation/case.md", said],
  "named:test-suite-other-case": ["Test/Evaluation/case.md", said],
  "named:answers": ["docs/eval-answers/case.md", said],
  "named:answers-other-case": ["docs/Eval-Answers/case.md", said],
  "named:heldout": ["src/x/HeldOut/case.md", said],
  "named:blind": ["notes/blind/case.md", said],
  "named:answer-key": ["notes/Answer-Key.md", said],
  "renamed:copy": ["docs/notes/reserves.md", said],
  "renamed:copy-with-canary": ["docs/notes/pools.md", () => said(true)],
  "renamed:comment-in-code": ["src/reserves.mjs", () => said().split("\n").map((l) => `// ${l}`).join("\n")],
  "renamed:paraphrase": ["docs/notes/lending.md", () => PARAPHRASE],
  "renamed:paraphrase-with-canary": ["docs/notes/repayments.md", () => `${PARAPHRASE}\n\n${CASE.canary}`],
});
export const KINDS = Object.freeze(Object.keys(PLACES));
const markerOf = (i) => `marker${String.fromCharCode(97 + i).repeat(8)}`;

function files() {
  return KINDS.map((kind, i) => { const [path, text] = PLACES[kind], m = markerOf(i), code = path.endsWith(".mjs"); return { kind, marker: m, path, text: code ? `${text()}\nexport function ${m}() { return "${m}"; }\n` : `# ${m}\n\n${text()}\n\nSee \`${m}Name\` and \`src/reserves.mjs\`. ${m}\n` }; });
}
const git = (dir, ...a) => execFileSync("git", ["-C", dir, "-c", "user.name=trial", "-c", "user.email=trial@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.ignorecase=false", ...a], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
const everything = (dir) => readdirSync(dir, { recursive: true, withFileTypes: true }).filter((e) => e.isFile()).map((e) => readFileSync(join(e.parentPath, e.name), "utf8")).join("\n");
const blobsOf = (dir, index) => (paths) => { const b = readBlobs(dir, paths.map((p) => index.files[p].blob)); return new Map(paths.map((p) => [p, b.get(index.files[p].blob)])); };

/** Each reader returns every text that leaves it, as one string. */
async function outputs(dir, revision, all) {
  const store = mkdtempSync(join(tmpdir(), "dsi-marker-store-"));
  try {
    const built = buildIndex({ repo: dir, name: NAME, rev: revision }), { index } = built; saveIndex(store, built);
    const pool = codePool({ index, read: blobsOf(dir, index) }), retriever = createRetriever({ code: pool, exclusion: NONE });
    const found = []; for (const f of all) found.push(await retriever.search({ query: f.marker, revision, as_of: AT, k: 20 }));
    const git = createGitEvidence({ clone: dir, repo: NAME, scope: [...new Set(all.map((f) => f.path.split("/")[0]))].flatMap((d) => [`${d}/`]), now: AT, limit: 50 });
    const cited = (p) => ({ kind: "git", path: p });
    return {
      "code-index": JSON.stringify(index),
      "code-index-cache": everything(store),
      "repository-search": found.map((r) => JSON.stringify(r.passages ?? [])).join("\n"),
      "assistant-evidence": all.map((f) => JSON.stringify(git.search({ question: f.marker, revision, release: "none", as_of: AT }).items)).join("\n"),
      "planning-facts": JSON.stringify(readRepository({ clone: dir, name: NAME, rev: revision, index }).data),
      "planning-facts-without-index": JSON.stringify(readRepository({ clone: dir, name: NAME, rev: revision }).data),
      "research-release": all.filter((f) => !releaseExcluded(NONE, { citation: cited(f.path) })).map((f) => f.text).join("\n"),
      "engineering-memory": all.filter((f) => !nowExcluded({ id: "exp.trial", body: { statement: f.text, citations: [cited(f.path)] } }, NONE)).map((f) => f.text).join("\n"),
      "repair-writer": [...readTree(dir, revision).files.values()].join("\n"),
    };
  } finally { rmSync(store, { recursive: true, force: true }); }
}

/** Does the content scan of the protocol stop the copy, whatever its path is? */
function detected(f) {
  const { canary, prompt, expected, ...slot } = CASE;
  const s = scan({ cases: [{ ...slot, prompt, text: prompt }], answers: [{ id: CASE.id, type: "json", expected, canary }], corpora: [{ id: f.kind, text: f.text }] });
  return s.findings.map((x) => x.code).sort(compare);
}

export async function markerTrial() {
  const dir = mkdtempSync(join(tmpdir(), "dsi-marker-")), all = files();
  try {
    git(dir, "init", "-q"); for (const f of all) { mkdirSync(dirname(join(dir, f.path)), { recursive: true }); writeFileSync(join(dir, f.path), f.text); }
    git(dir, "add", "-f", "."); git(dir, "commit", "-qm", "trial"); const revision = gitRead(dir, ["rev-parse", "HEAD"]).stdout.toString("latin1").trim();
    const out = await outputs(dir, revision, all);
    const readers = Object.fromEntries(Object.entries(out).map(([name, text]) => [name, all.filter((f) => text.includes(f.marker)).map((f) => f.kind)]));
    const scanned = Object.fromEntries(all.filter((f) => f.kind.startsWith("renamed:")).map((f) => [f.kind, detected(f)]));
    const named = Object.entries(readers).filter(([, l]) => l.some((k) => k.startsWith("named:"))).map(([r]) => r).sort(compare);
    return seal({
      schema: "dsi.marker-trial/1", places: KINDS.length, readers, content_scan: scanned,
      leaks_by_name: named, hidden_from_every_rule: Object.keys(scanned).filter((k) => !scanned[k].length),
    });
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) console.log(JSON.stringify(await markerTrial(), null, 2));
