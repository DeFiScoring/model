// Times a task at a fixed size and at twice that size, in one process and on one runtime.
import { availableParallelism } from "node:os";
import { performance } from "node:perf_hooks";
import { compare } from "../../src/lib/canonical.mjs";

/** A stand-in for the test context, so that the synthetic fixtures of the tests can be used here. Returns what `fn` returns. */
export async function withFixtures(fn) {
  const done = [];
  try { return await fn({ after: (f) => done.push(f) }); } finally { for (const f of done.reverse()) await f(); }
}

const round = (n) => Math.round(n * 100) / 100;
export function summary(values) {
  const v = [...values].sort((a, b) => a - b);
  const half = v.length / 2;
  return { median: round((v[Math.ceil(half) - 1] + v[Math.floor(half)]) / 2), min: round(v[0]), max: round(v.at(-1)) };
}

/** Runs fn and returns its time in milliseconds with its result. */
export async function timed(fn) {
  const t = performance.now();
  const value = await fn();
  return { ms: performance.now() - t, value };
}

/**
 * @param sample (size) → { metric: milliseconds or [milliseconds] }. It checks its own result and throws when it is wrong.
 * @returns a summary for each metric at `size` and at twice `size`, and how much the median grew.
 *   The two sizes take turns, so that a busy moment does not hit only one of them.
 */
export async function measure({ name, unit, size, runs, sample }) {
  if (![size, runs].every((n) => Number.isSafeInteger(n) && n > 0)) throw new TypeError("size and runs are positive integers");
  const seen = { [size]: {}, [size * 2]: {} };
  await sample(size); // The first run also loads and compiles code. It is not counted.
  for (let i = 0; i < runs; i++) for (const n of [size, size * 2]) for (const [k, ms] of Object.entries(await sample(n))) (seen[n][k] ??= []).push(...[ms].flat());
  const metrics = {};
  for (const k of Object.keys(seen[size]).sort(compare)) {
    const [one, two] = [size, size * 2].map((n) => summary(seen[n][k]));
    metrics[k] = { [size]: one, [size * 2]: two, growth: round(two.median / one.median) };
  }
  return { name, unit, sizes: [size, size * 2], runs, node: process.versions.node, processors: availableParallelism(), milliseconds: metrics };
}

/** Command line: [SIZE] [RUNS]. */
export async function print(spec, [size = spec.size, runs = spec.runs] = process.argv.slice(2)) {
  console.log(JSON.stringify(await measure({ ...spec, size: Number(size), runs: Number(runs) }), null, 2));
}
