// dsi research plan BEFORE.json AFTER.json --at TIME. Prints counts only. The gaps go to the private research store.
import fs from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { pretty } from "../lib/canonical.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { stateRoot, storeDir } from "../lib/state-dir.mjs";
import { findGaps } from "./gaps.mjs";
import { openQueue } from "./queue.mjs";
import { diffSnapshots } from "./snapshot.mjs";

export const name = "research";
export const summary = "Research gaps from two offline snapshots: research plan BEFORE.json AFTER.json --at TIME [--withdrawn FILE.json]";
const json = (f) => { try { return JSON.parse(fs.readFileSync(f, "utf8")); } catch { return fail("usage", "input_unreadable"); } };

export async function run(argv, io) {
  let args;
  try { args = parseArgs({ args: argv, allowPositionals: true, options: { at: { type: "string" }, withdrawn: { type: "string" } } }); } catch { fail("usage", "invalid_arguments"); }
  const [verb, before, after] = args.positionals, at = args.values.at;
  if (verb !== "plan" || args.positionals.length !== 3 || !at) fail("usage", "invalid_arguments", summary);
  const withdrawn = args.values.withdrawn ? json(args.values.withdrawn) : [];
  if (!Array.isArray(withdrawn) || withdrawn.some((x) => typeof x !== "string")) fail("usage", "invalid_arguments", "withdrawn has to be a list of IDs");
  const env = io.env ?? process.env, snapshot = json(after), diff = diffSnapshots(json(before), snapshot, { withdrawn }), gaps = findGaps({ diff, snapshot, withdrawn, at });
  const queue = openQueue({ dir: path.join(storeDir("research", env), "queue"), watermark: path.join(stateRoot(env), "watermarks", "research-queue.json"), withdrawn: () => withdrawn });
  const counts = queue.submit(gaps, { at }), by_type = {};
  for (const i of queue.list({ at })) by_type[i.gap.type] = (by_type[i.gap.type] ?? 0) + 1;
  io.out(pretty({ schema: "dsi.research-plan.v1", from: diff.from, to: diff.to, queue: counts, open: by_type, revocations: args.values.withdrawn ? "supplied" : "none supplied" }));
  return EXIT.ok;
}
