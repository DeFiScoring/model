// How long one whole verification takes with real isolation: six runs of the verifier's cases, static checks, reviews and
// the receipt. Synthetic data only. Run it on a disposable machine:
//   node test/review/fixtures/measure.mjs [files ...]
import { performance } from 'node:perf_hooks';
import { realRunner } from '../../isolation/fixtures/jail-harness.mjs';
import { fix, reviewHarness } from './review-harness.mjs';

const after = []; const t = { after: (f) => after.push(f) }; const RUNS = 5;
try {
  const runner = await realRunner(t); const sizes = process.argv.slice(2).map(Number);
  for (const files of sizes.length ? sizes : [1, 3, 5]) {
    const h = reviewHarness(t, { runner, start: Date.now() }); const ms = []; let result;
    const c = h.candidate(fix(undefined, Array.from({ length: files - 1 }, (_, i) => ({ path: `src/more-${i}.mjs`, mode: '100644', content: 'export const x = 1;\n' }))));
    for (let i = 0; i < RUNS; i += 1) { const begin = performance.now(); ({ result } = (await h.verify(c)).envelope.receipt); ms.push(Math.round(performance.now() - begin)); }
    ms.sort((a, b) => a - b); console.log(JSON.stringify({ files, runs: RUNS, result, median_ms: ms[2], max_ms: ms.at(-1) }));
  }
} finally { for (const f of after.reverse()) await f(); }
