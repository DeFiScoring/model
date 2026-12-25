// Builds the 100-case development suite from the family definitions. The build
// is a pure function of the family code and SUITE_SEED, so a second checkout
// produces byte-identical files.
import quant from "./eval-answers/families/quant.mjs";
import chain from "./eval-answers/families/chain.mjs";
import protocol from "./eval-answers/families/protocol.mjs";
import engineering, { repair } from "./eval-answers/families/engineering.mjs";
import { ANSWER_NOTE, REPAIR_NOTE } from "./notes.mjs";
import { caseRecord, setDigest } from "./contamination.mjs";
import { isIdentity } from "./holdout.mjs";
import { rng } from "../../src/validation/kernel/prng.mjs";
import { canonicalJson, digest, sha256Hex } from "../../src/validation/kernel/canonical.mjs";

export const SUITE_ID = "dsi-dev", SUITE_VERSION = "1.0.0", SUITE_SEED = "dsi-dev/1";
export const ALLOCATION = Object.freeze({ engineering: 35, protocol: 20, quant: 25, chain: 20 });
const PREFIX = { engineering: "eng", protocol: "pro", quant: "qnt", chain: "chn" };
const FLAGS = Object.freeze({ split: "development", synthetic: true, may_train: false, may_index: false, may_retrieve: false, qualification_eligible: false });

/** Distinct inputs for siblings: two cases of a family never share an instance. */
function instances(f) {
  const out = [], seen = new Set();
  for (let i = 0; i < f.count; i++) {
    for (let salt = 0; ; salt++) {
      const seed = `${SUITE_SEED}:${f.family}:${i}:${salt}`, input = f.make(rng(seed), i), key = canonicalJson(input);
      if (seen.has(key)) { if (salt > 50) throw new Error(`cannot vary ${f.family}`); continue; }
      seen.add(key); out.push({ seed, input }); break;
    }
  }
  return out;
}

function build() {
  const tasks = [], answers = [], slots = [];
  const push = (category, n, f, task, answer, extra) => {
    const id = `${PREFIX[category]}-${String(n).padStart(3, "0")}`;
    const t = { id, category, kind: extra.kind, ...task };
    const a = { id, ...answer, canary: `dsi-canary-${sha256Hex(`${SUITE_SEED}:canary:${id}`).slice(0, 24)}` };
    tasks.push(t); answers.push(a);
    slots.push({
      id, category, kind: extra.kind, family: f.family, root_cause: f.root_cause, lineage: `synthetic/${f.family}`, difficulty: extra.difficulty, mandatory: extra.mandatory,
      as_of: extra.as_of, seed: extra.seed, baseline_commit: null, source: "synthetic", oracle_owner: "session-03-validation", oracle: extra.oracle,
      status: "authored", adjudication: "pending_independent_review", run_status: "unrun", task_digest: digest(t), answer_digest: digest(a), ...FLAGS,
    });
  };
  const counters = {};
  const next = (c) => (counters[c] = (counters[c] ?? 0) + 1);
  for (const f of repair) push("engineering", next("engineering"), f, { prompt: `${f.issue}\n\n${REPAIR_NOTE}`, input: { files: f.files }, response: { files: "object<path, text>" } }, { type: "repair", reference: f.reference, imports: f.imports, f2p: f.f2p, p2p: f.p2p },
    { kind: f.kind, difficulty: f.difficulty, mandatory: false, as_of: "2026-04-10T00:00:00Z", seed: null, oracle: "executed fail-to-pass and pass-to-pass tests" });
  for (const [category, families] of [["engineering", engineering], ["protocol", protocol], ["quant", quant], ["chain", chain]]) {
    for (const f of families) instances(f).forEach(({ seed, input }, i) => {
      const expected = f.reference(structuredClone(input)), second = f.check(structuredClone(input));
      if (canonicalJson(expected) !== canonicalJson(second)) throw new Error(`oracle disagreement in ${f.family}[${i}]`);
      push(category, next(category), f, { prompt: `${f.prompt}\n\n${ANSWER_NOTE}`, input, response: f.format }, { type: "json", expected },
        { kind: f.kind ?? { protocol: "protocol-research", quant: "domain-calculation", chain: "chain-reconstruction" }[category], difficulty: f.difficulty[i], mandatory: f.mandatory ?? f.kind === "security", as_of: f.as_of, seed, oracle: "reference and separately written cross-check agree" });
    });
  }
  const head = { suite: SUITE_ID, version: SUITE_VERSION };
  const manifest = {
    schema: "dsi.benchmark-manifest/1", ...head, seed: SUITE_SEED, allocation: ALLOCATION,
    notice: "Public synthetic development cases. A result on this suite is never blind evidence and cannot qualify any level.",
    adjudication_roles: { author: "session-03-validation", independent_reviewer: null, owner: null }, slots,
  };
  return { manifest, tasks: { schema: "dsi.benchmark-tasks/1", ...head, ...FLAGS, tasks }, answers: { schema: "dsi.benchmark-answers/1", ...head, ...FLAGS, answers } };
}

let cached;
export const suite = () => (cached ??= build());
export const ARTIFACTS = Object.freeze({ manifest: "benchmark/manifest.v1.json", tasks: "benchmark/tasks.v1.json" });
/** The public cases as the contamination scan sees them, and their joint digest. */
export const developmentRecords = () => suite().manifest.slots.map((s, i) => caseRecord(s, suite().tasks.tasks[i]));
export const developmentDigest = () => setDigest(developmentRecords());
export const render = (doc) => `${JSON.stringify(doc, null, 1)}\n`;

/** Structural rules for a manifest: allocation, ownership, status and honesty of empty slots. */
export function manifestProblems(m) {
  if (!Array.isArray(m?.slots) || !m.adjudication_roles) return ["structure"];
  const p = [], ids = new Set(), { author, independent_reviewer: reviewer } = m.adjudication_roles;
  if (canonicalJson(m.allocation ?? null) !== canonicalJson(ALLOCATION)) p.push("allocation_changed");
  for (const s of m.slots) {
    if (ids.has(s.id)) p.push(`duplicate_slot:${s.id}`); ids.add(s.id);
    if (!s.oracle_owner) p.push(`oracle_owner_missing:${s.id}`);
    if (!["empty", "authored", "adjudicated", "retired"].includes(s.status)) p.push(`status_invalid:${s.id}`);
    if (s.status === "empty" && (s.run_status !== "unrun" || s.task_digest || s.answer_digest)) p.push(`empty_slot_not_unrun:${s.id}`);
    if (s.status !== "empty" && !(s.task_digest && s.answer_digest)) p.push(`digest_missing:${s.id}`);
    if (!["pending_independent_review", "agreed", "disputed"].includes(s.adjudication)) p.push(`adjudication_invalid:${s.id}`);
    if ((s.status === "adjudicated") !== (s.adjudication === "agreed")) p.push(`adjudication_mismatch:${s.id}`);
    if ((s.status === "adjudicated" || s.adjudication === "agreed") && (!isIdentity(reviewer) || [author, s.oracle_owner].includes(reviewer))) p.push(`adjudicated_without_reviewer:${s.id}`);
    if (s.split !== "development" || s.qualification_eligible !== false) p.push(`development_marked_eligible:${s.id}`);
    if (!Object.hasOwn(ALLOCATION, s.category)) p.push(`category_unknown:${s.id}`);
  }
  for (const [c, n] of Object.entries(ALLOCATION)) { const k = m.slots.filter((s) => s.category === c).length; if (k !== n) p.push(`allocation:${c}:${k}/${n}`); }
  return p;
}
