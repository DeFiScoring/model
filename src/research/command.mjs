// dsi research plan, check and maintain. Prints counts and IDs only. The gaps go to the private research store.
import fs from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { pretty, sha256 } from "../lib/canonical.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { stateRoot, storeDir } from "../lib/state-dir.mjs";
import { exclusionList } from "../knowledge/release/exclusion.mjs";
import { createImpactMap } from "../knowledge/release/impact.mjs";
import { worklistFrom } from "../knowledge/release/command.mjs";
import { openJournal } from "../memory/journal.mjs";
import { openMemory } from "../memory/store.mjs";
import { findGaps } from "./gaps.mjs";
import { checkScope, maintenanceSteps, runMaintenance } from "./maintenance.mjs";
import { QUESTIONS } from "./questions.mjs";
import { openQueue } from "./queue.mjs";
import { reliabilityFindings } from "./reliability.mjs";
import { diffSnapshots } from "./snapshot.mjs";

export const name = "research";
export const summary = "Research gaps from two offline snapshots: research plan BEFORE.json AFTER.json --at TIME [--withdrawn FILE.json] | research check INPUT.json --at TIME [--withdrawn FILE.json] | research maintain SCOPE.json --at TIME [--dry-run]";
const INPUTS = ["graph", "records", "uses", "coverage", "chain_ids", "implementations"];
const json = (f) => { try { return JSON.parse(fs.readFileSync(f, "utf8")); } catch { return fail("usage", "input_unreadable"); } };

/** Runs one scope once. For a schedule, call it from cron or a timer of the system. Nothing here installs one. */
async function maintain(file, { at, dry_run, io }) {
  const env = io.env ?? process.env, scope = checkScope(json(file)), root = stateRoot(env), mark = (n) => path.join(root, "watermarks", n), dirs = { queue: path.join(root, "research", "queue"), attempts: path.join(root, "attempts"), verified: path.join(root, "verified"), log: path.join(root, "research", "maintenance") };
  const inputs = {}, input_digests = {};
  for (const [name, rel] of Object.entries(scope.inputs)) {
    const at_ = path.resolve(path.dirname(file), rel);
    let bytes;
    try { if (fs.statSync(at_).size > scope.limits.max_input_bytes) fail("refused", "input_too_large", name); bytes = fs.readFileSync(at_); inputs[name] = JSON.parse(bytes); } catch (e) { if (e.kind) throw e; fail("usage", "input_unreadable", name); }
    input_digests[name] = sha256(bytes);
  }
  if (inputs.reliability && Object.keys(inputs.reliability).some((k) => !INPUTS.includes(k))) fail("usage", "invalid_arguments", "reliability");
  // Opening a store creates its directory. A dry run leaves the disk as it is, so it only opens what is there.
  const may = (dir) => !dry_run || fs.existsSync(path.join(dir, "journal.jsonl")), given = inputs.withdrawn ?? [], ids = Array.isArray(given) ? given : given?.withdrawn;
  const queue = may(dirs.queue) ? openQueue({ dir: dirs.queue, watermark: mark("research-queue.json"), withdrawn: () => ids }) : null;
  const memory = fs.existsSync(path.join(dirs.verified, "journal.jsonl")) ? openMemory({ attempts: dirs.attempts, verified: dirs.verified, watermarks: path.join(root, "watermarks"), impact: createImpactMap(), exclusion: inputs.exclusion ? exclusionList(inputs.exclusion) : null, revocations: () => (Array.isArray(given) ? null : given) }) : null;
  const journal = may(dirs.log) ? openJournal({ dir: dirs.log, watermark: mark("maintenance.json") }) : null, worklist = inputs.release && fs.existsSync(path.join(root, "research", "objects")) ? () => worklistFrom(inputs.release, { env, at }).worklist : null;
  const stop = new AbortController(), halt = () => stop.abort(), signals = ["SIGINT", "SIGTERM"];
  for (const s of signals) process.once(s, halt);
  try {
    const receipt = await runMaintenance({ scope, input_digests, steps: maintenanceSteps({ scope, inputs, queue, memory, worklist, at }), at, journal: dry_run ? null : journal, past: dry_run && journal ? journal.entries() : [], dir: dirs.log, dry_run, signal: io.signal ? AbortSignal.any([io.signal, stop.signal]) : stop.signal });
    io.out(pretty(receipt));
    return receipt.status === "complete" ? EXIT.ok : EXIT.failed;
  } finally { for (const s of signals) process.off(s, halt); }
}

export async function run(argv, io) {
  let args;
  try { args = parseArgs({ args: argv, allowPositionals: true, options: { at: { type: "string" }, withdrawn: { type: "string" }, "dry-run": { type: "boolean" } } }); } catch { fail("usage", "invalid_arguments"); }
  const [verb, before, after] = args.positionals, at = args.values.at;
  if (verb === "maintain" && before && args.positionals.length === 2 && at && !args.values.withdrawn) return maintain(before, { at, dry_run: args.values["dry-run"] === true, io });
  if (args.values["dry-run"]) fail("usage", "invalid_arguments", "--dry-run belongs to maintain");
  if (!at || !(verb === "plan" && args.positionals.length === 3) && !(verb === "check" && args.positionals.length === 2)) fail("usage", "invalid_arguments", summary);
  const given = args.values.withdrawn ? json(args.values.withdrawn) : [];
  if (!Array.isArray(given) || given.some((x) => typeof x !== "string")) fail("usage", "invalid_arguments", "withdrawn has to be a list of IDs");
  const env = io.env ?? process.env;
  const queue = openQueue({ dir: path.join(storeDir("research", env), "queue"), watermark: path.join(stateRoot(env), "watermarks", "research-queue.json"), withdrawn: () => given });
  // The queue remembers earlier withdrawals, so a run without the file still leaves them out.
  const withdrawn = queue.withdrawn(), revocations = args.values.withdrawn ? "supplied" : "none supplied";
  if (verb === "check") {
    const input = json(before);
    if (input === null || typeof input !== "object" || Object.keys(input).some((k) => !INPUTS.includes(k))) fail("usage", "invalid_arguments", `input has to be an object with ${INPUTS.join(", ")}`);
    const { findings, not_checked } = reliabilityFindings({ ...input, withdrawn, at }), found = {}, urgent = {};
    for (const f of findings) found[f.type] = (found[f.type] ?? 0) + 1;
    // The questions R01 to R18 belong to "research plan".
    const counts = queue.submit(findGaps({ findings, answered: QUESTIONS.map((q) => q.id), withdrawn, at }), { at });
    for (const i of queue.list({ at })) urgent[i.gap.priority] = (urgent[i.gap.priority] ?? 0) + 1;
    io.out(pretty({ schema: "dsi.research-check.v1", found, not_checked, queue: counts, open_by_priority: urgent, revocations, withdrawn: withdrawn.length }));
    return EXIT.ok;
  }
  const snapshot = json(after), diff = diffSnapshots(json(before), snapshot, { withdrawn }), gaps = findGaps({ diff, snapshot, withdrawn, at });
  const counts = queue.submit(gaps, { at }), by_type = {};
  for (const i of queue.list({ at })) by_type[i.gap.type] = (by_type[i.gap.type] ?? 0) + 1;
  io.out(pretty({ schema: "dsi.research-plan.v1", from: diff.from, to: diff.to, queue: counts, open: by_type, revocations, withdrawn: withdrawn.length }));
  return EXIT.ok;
}
