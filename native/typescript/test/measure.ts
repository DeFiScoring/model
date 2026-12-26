// Prints latency, throughput and peak memory of real calls to a local process, at one and at two times the load. Not a test: it judges nothing.
// Run: npm run measure
import { performance } from "node:perf_hooks";
import { Client, canonicalDigest } from "../src/index.ts";
import { any, peer } from "./support.ts";

const round = (n: number) => Math.round(n * 100) / 100;
for (const inFlight of [4, 8]) {
  const client = new Client({ transport: peer("serve"), maxInFlight: inFlight });
  const times: number[] = [];
  let failed = 0;
  let next = 0;
  const calls = inFlight * 500;
  await client.call(canonicalDigest, { value: "warm" }, { deadlineMs: 10_000 });
  const start = performance.now();
  await Promise.all(
    Array.from({ length: inFlight }, async () => {
      while (next < calls) {
        const n = next++;
        const at = performance.now();
        // Every tenth call is refused by the service, because a refusal costs time too.
        const call = client.call(
          n % 10 === 9 ? any("unknown") : canonicalDigest,
          { value: { n, text: "x".repeat(1000) } },
          { deadlineMs: 10_000 },
        );
        await call.catch(() => failed++);
        times.push(performance.now() - at);
      }
    }),
  );
  const seconds = (performance.now() - start) / 1000;
  await client.close();
  times.sort((a, b) => a - b);
  const at = (q: number) => round(times[Math.ceil(times.length * q) - 1] ?? Number.NaN);
  process.stdout.write(
    `${JSON.stringify({ in_flight: inFlight, calls, refused: failed, p50_ms: at(0.5), p95_ms: at(0.95), calls_per_second: Math.round(calls / seconds), client_peak_mb: Math.round(process.resourceUsage().maxRSS / 1024) })}\n`,
  );
}
