// node benchmarks/hardware/cli.mjs inventory [DIR ...] | feasibility | plan | trial FILE.json
import { readFileSync } from "node:fs";
import { pretty } from "../../src/lib/canonical.mjs";
import { CONTEXTS, REQUESTS, plan, refusals, runTrial, table } from "./trials.mjs";
import { inventory } from "./inventory.mjs";
import { fit, loadCandidates, loadHosts } from "./manifest.mjs";

const gb = (n) => (n === null || n === undefined ? "unknown" : (n / 1e9).toFixed(1));

export function feasibility(candidates = loadCandidates().candidates, hosts = loadHosts().hosts) {
  const out = ["| Host | Candidate | Context x requests | Needs, GB (estimate) | Budget, GB (estimate) | Result |", "|---|---|---|---|---|---|"];
  for (const h of hosts) for (const c of candidates) for (const [context_tokens, requests] of [[CONTEXTS[0], REQUESTS[0]], [CONTEXTS[1], REQUESTS[1]]]) {
    const r = fit(c, h, { context_tokens, requests }), f = r.footprint;
    out.push(`| ${h.id} | ${c.id} | ${context_tokens} x ${requests} | ${f ? (f.total_bytes === null ? `more than ${gb(f.at_least_bytes)}` : gb(f.total_bytes)) : "unknown"} | ${gb(r.budget_bytes)} | ${r.reason.replaceAll("_", " ")} |`);
  }
  return `${out.join("\n")}\n`;
}

/** A trial of a real candidate must pass every refusal rule. A synthetic one only checks the harness. */
export function gate(spec, candidates = loadCandidates().candidates, hosts = loadHosts().hosts) {
  if (spec.synthetic === true) return [];
  const c = candidates.find((x) => x.id === spec.candidate), h = hosts.find((x) => x.id === spec.host);
  if (!c || !h) return ["unknown_candidate_or_host"];
  const why = refusals(c, h, spec, { runtime: spec.target?.dialect, telemetry: spec.telemetry ?? [], accept_unknown: spec.accept_unknown ?? [] });
  if (!c.files.some((f) => f.sha256 === spec.target?.weights_sha256)) why.push("weights_not_in_manifest");
  return why;
}

if (import.meta.main ?? process.argv[1]?.endsWith("benchmarks/hardware/cli.mjs")) {
  const [action, file] = process.argv.slice(2);
  if (action === "inventory") process.stdout.write(pretty(await inventory({ model_dirs: process.argv.slice(3) })));
  else if (action === "feasibility") process.stdout.write(feasibility());
  else if (action === "plan") process.stdout.write(pretty(table("proposed", plan(loadCandidates().candidates, loadHosts().hosts)).rows));
  else if (action === "trial" && file) {
    const spec = JSON.parse(readFileSync(file, "utf8"));
    const why = gate(spec);
    if (why.length) { process.stderr.write(`refused: ${why.join(", ")}\n`); process.exitCode = 3; } else {
      const row = await runTrial(spec);
      process.stdout.write(pretty(row));
      process.exitCode = row.outcome === "completed" ? 0 : 1;
    }
  } else { process.stderr.write("usage: cli.mjs inventory [DIR ...] | feasibility | plan | trial FILE.json\n"); process.exitCode = 2; }
}
