// Reduces a failing input to a minimal regression fixture and pairs it with a negative example.
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

/** Delta debugging. Removing any single part of the result makes the failure disappear. */
export async function minimize(parts, fails, { max_runs = 2000 } = {}) {
  let runs = 0;
  const check = async (x) => { if (++runs > max_runs) fail("abstained", "fixture_run_limit"); return (await fails(x)) === true; };
  if (!(await check(parts))) fail("abstained", "failure_not_reproduced");
  let kept = [...parts], pieces = 2;
  while (kept.length > 1) {
    const size = Math.ceil(kept.length / pieces);
    let smaller = null;
    for (let at = 0; at < kept.length && !smaller; at += size) { const rest = [...kept.slice(0, at), ...kept.slice(at + size)]; if (rest.length && await check(rest)) smaller = rest; }
    if (smaller) { kept = smaller; pieces = Math.max(2, pieces - 1); } else if (size === 1) break; else pieces = Math.min(kept.length, pieces * 2);
  }
  return { parts: kept, runs };
}

/**
 * negative looks like the failure and must not fail. It marks where the lesson stops.
 * repeats guards against a flaky failure, which cannot be a regression test.
 */
export async function buildFixture({ parts, negative, fails, scope, counterevidence = [], repeats = 3 }) {
  if (!Array.isArray(negative) || !negative.length || !Array.isArray(scope) || !scope.length) fail("usage", "fixture_needs_negative_example_and_scope");
  const small = await minimize(parts, fails);
  for (let i = 0; i < repeats; i++) {
    if ((await fails(small.parts)) !== true) fail("abstained", "failure_is_flaky");
    if ((await fails(negative)) !== false) fail("abstained", "negative_example_fails_too");
  }
  const body = { schema: "dsi.regression-fixture.v1", positive: small.parts, negative, scope, counterevidence };
  return { ...body, digest: digest(body), runs: small.runs + repeats * 2 };
}
