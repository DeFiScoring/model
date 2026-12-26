// dsi release prepare: says what is missing before a release. Prints counts. The list stays in the private research store.
import fs from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { listCandidates } from "../../intake/importer.mjs";
import { openStore } from "../../intake/store.mjs";
import { pretty } from "../../lib/canonical.mjs";
import { EXIT, fail } from "../../lib/errors.mjs";
import { stateRoot, storeDir } from "../../lib/state-dir.mjs";
import { openAdmissionLog } from "./admissions.mjs";
import { exclusionList } from "./exclusion.mjs";
import { prepareRelease, rightsReport } from "./prepare.mjs";

export const name = "release";
export const summary = "What a knowledge release still needs: release prepare INPUT.json --at TIME";
const INPUT = ["grants", "framings", "exclusion", "purpose", "audience", "decisions"];

/** Changes no record and no admission. Opening a store that does not exist creates its empty directories. input: the content of INPUT.json. */
export function worklistFrom(input, { env, at }) {
  const { grants = [], framings = {}, exclusion, purpose, audience, decisions = [] } = input ?? {};
  if (Object.keys(input ?? {}).some((k) => !INPUT.includes(k)) || !Array.isArray(grants) || !Array.isArray(decisions) || framings === null || typeof framings !== "object" || typeof purpose !== "string" || typeof audience !== "string") fail("usage", "invalid_arguments", `input: ${INPUT.join(", ")}`);
  // Without the list of the evaluation owner nobody knows what is evaluation material, so everything stays blocked.
  const port = exclusion ? exclusionList(exclusion) : null, root = storeDir("research", env), candidates = listCandidates(openStore(root));
  const dir = path.join(root, "admissions"), watermark = path.join(stateRoot(env), "watermarks", "admissions.json");
  // Opening a log creates its directory. No log and an empty one mean the same here. A watermark without its log is a loss, and opening reports it.
  const log = fs.existsSync(dir) || fs.existsSync(watermark) ? openAdmissionLog({ dir, watermark }) : null;
  return { root, exclusion: Boolean(exclusion), worklist: prepareRelease({ candidates, grants, framings, exclusion: port, log, decisions, at }), rights: rightsReport({ candidates, grants, purpose, audience, at }) };
}

export async function run(argv, io) {
  let args;
  try { args = parseArgs({ args: argv, allowPositionals: true, options: { at: { type: "string" } } }); } catch { fail("usage", "invalid_arguments"); }
  const [verb, file, ...rest] = args.positionals, { at } = args.values;
  if (verb !== "prepare" || !file || rest.length || !at) fail("usage", "invalid_arguments", summary);
  let input;
  try { input = JSON.parse(fs.readFileSync(file, "utf8")); } catch { fail("usage", "input_unreadable"); }
  const { root, exclusion, worklist, rights } = worklistFrom(input, { env: io.env ?? process.env, at });
  fs.writeFileSync(path.join(root, "release-worklist.json"), pretty({ worklist, rights }), { mode: 0o600 });
  io.out(pretty({ schema: worklist.schema, at, counts: worklist.counts, blockers: worklist.blockers, propose_withdrawal: worklist.propose_withdrawal.length, rights: rights.totals, exclusion: exclusion ? "supplied" : "missing, everything is blocked", private_files: ["release-worklist.json"] }));
  return worklist.lines.length && worklist.lines.every((l) => l.status === "admitted") && !worklist.propose_withdrawal.length ? EXIT.ok : EXIT.failed;
}
