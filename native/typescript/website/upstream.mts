// Runs one pinned website module that calculates coverage. Error text is dropped, because it can repeat input rows.
// The module refuses with a plain Error. Any other type means that it broke, which is not a refusal.
import { load, readJobs } from "./jobs.mts";

const file = process.argv[3];
if (!file) throw new Error("usage: PROGRAM FOLDER FILE");
const { run } = await load(file);
const jobs = (await readJobs()) as { csv: string; decision: unknown }[];
const out = jobs.map(({ csv, decision }) => {
  try {
    return { ok: run(csv, decision) };
  } catch (error) {
    if (!(error instanceof Error) || error.constructor !== Error) return { crashed: true };
    return { refused: true, repeats_input: error.message.includes("private-marker") };
  }
});
// JSON has no NaN or Infinity, so they are named.
const named = (_: string, value: unknown) => (typeof value === "number" && !Number.isFinite(value) ? { nonfinite: String(value) } : value);
process.stdout.write(JSON.stringify(out, named));
