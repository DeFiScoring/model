// "Fails before, passes after" from one run each is also what a random failure looks like. Both sides must give the same answer every time.
import { failuresOf } from "./failure.mjs";
import { runTestFile, withReplica } from "./replica.mjs";

// A test that fails with chance p looks repaired with chance p^n * (1-p)^n, so at most 4^-n: less than one in a million.
export const ROUNDS = 10;

/**
 * Runs the test on both trees in turn and stops at the first other answer.
 * @returns { ok, rounds, before_failed, after_passed }
 */
export function repeated({ name, before, after, testFile, target, run = runTestFile, rounds = ROUNDS }) {
  const seen = { ok: true, rounds: 0, before_failed: 0, after_passed: 0 };
  return withReplica(name, before, (old) => withReplica(name, after, (fresh) => {
    while (seen.ok && seen.rounds < rounds) {
      seen.rounds++;
      if (failuresOf([run(old, testFile)]).some((s) => s.digest === target.digest)) seen.before_failed++;
      const rows = run(fresh, testFile).tests.filter((t) => t.name === target.test);
      if (rows.length && rows.every((t) => t.state === "passed")) seen.after_passed++;
      seen.ok = seen.before_failed === seen.rounds && seen.after_passed === seen.rounds;
    }
    return seen;
  }));
}
