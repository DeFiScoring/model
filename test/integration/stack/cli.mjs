// node test/integration/stack/cli.mjs manifest|rehearse|verify|compare. It reads GitHub and Git, and writes only the files you name.
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { pretty } from "../../../src/lib/canonical.mjs";
import { DsiError, EXIT, fail } from "../../../src/lib/errors.mjs";
import { buildManifest, fromGitHub, manifestProblem, staleReasons } from "./graph.mjs";
import { ancestry } from "./rehearse.mjs";
import { regressions, rehearse } from "./checks.mjs";
import { reportProblem } from "./report.mjs";

const USAGE = `manifest --git DIR --repo OWNER/REPO --out FILE [--root main] [--only N,N]
rehearse --git DIR --manifest FILE --out FILE [--scenarios DIGEST] [--website DIR] [--node FILE] [--work DIR]
verify   --git DIR --report FILE [--expect DIGEST]  Is the report intact, and does it still describe the open pull requests?
compare  --report FILE --baseline FILE  Slower or larger than an earlier run on the same runtime
`;
const json = (f) => JSON.parse(readFileSync(f, "utf8"));

/** Open pull requests and branch tips, both read from the remote now. */
function live(git, repo) {
  if (!/^[\w.-]+\/[\w.-]+$/.test(repo ?? "")) fail("usage", "bad_repo");
  const pulls = [];
  for (let page = 1; ; page++) {
    const rows = JSON.parse(execFileSync("gh", ["api", `repos/${repo}/pulls?state=open&per_page=100&page=${page}`], { encoding: "utf8", maxBuffer: 1 << 28 }));
    pulls.push(...rows);
    if (rows.length < 100) break;
  }
  const heads = execFileSync("git", ["-C", git, "ls-remote", "--heads", "origin"], { encoding: "utf8", maxBuffer: 1 << 26 });
  return { pulls: fromGitHub(pulls), tips: new Map(heads.trim().split("\n").map((l) => { const [oid, ref] = l.split("\t"); return [ref.slice("refs/heads/".length), oid]; })) };
}

// A person has to see that a pass rests on files that somebody stated to have read.
const scenarioLines = (r) => (r.scenarios.source === "harness" && !r.scenarios.differ.length ? [] : [`scenario files ${r.scenarios.tested}, compared with: ${r.scenarios.source}`, ...r.scenarios.differ.map((f) => `differs: ${f}`)]);

async function main(argv) {
  const { positionals: [action], values: o } = parseArgs({ args: argv, allowPositionals: true, options: Object.fromEntries(["scenarios", "git", "repo", "out", "root", "only", "manifest", "website", "node", "work", "report", "baseline", "expect"].map((k) => [k, { type: "string" }])) });
  const need = (...keys) => { for (const k of keys) if (!o[k]) fail("usage", `missing_${k}`); };
  if (action === "manifest") {
    need("git", "repo", "out");
    const m = buildManifest({ repo: o.repo, root: o.root ?? "main", ...live(o.git, o.repo), isAncestor: ancestry(o.git), only: o.only ? o.only.split(",").map(Number) : null });
    writeFileSync(o.out, pretty(m));
    console.log(`${m.digest}\n${m.order.map((n) => `#${n}`).join(" ")}`);
    return EXIT.ok;
  }
  if (action === "rehearse") {
    need("git", "manifest", "out");
    const m = json(o.manifest);
    if (manifestProblem(m)) fail("drift", manifestProblem(m));
    const r = await rehearse({ source: o.git, manifest: m, website: o.website, node: o.node, workRoot: o.work, scenarios: o.scenarios });
    writeFileSync(o.out, pretty(r));
    console.log([r.digest, r.result, ...r.blockers, ...scenarioLines(r), ...r.joints.filter((j) => j.state !== "connected").map((j) => `joint ${j.state}: ${j.id} (${j.issues.map((i) => `#${i}`).join(", ")})`)].join("\n"));
    return r.result === "rehearsal_passed" ? EXIT.ok : r.result === "failed" ? EXIT.failed : EXIT.abstained;
  }
  if (action === "verify") {
    need("git", "report");
    const r = json(o.report);
    const why = reportProblem(r);
    if (why) fail("drift", why);
    // Anybody can write a report with a fitting digest. Only a digest from another place shows that it is the same report.
    if (o.expect && o.expect !== r.digest) fail("drift", "another_report");
    const stale = staleReasons(r.manifest, { ...live(o.git, r.manifest.repo), isAncestor: ancestry(o.git) });
    console.log(stale.length ? ["invalid", ...stale].join("\n") : ["current", r.result, ...scenarioLines(r)].join("\n"));
    return stale.length ? EXIT.drift : r.result === "rehearsal_passed" ? EXIT.ok : r.result === "failed" ? EXIT.failed : EXIT.abstained;
  }
  if (action === "compare") {
    need("report", "baseline");
    const [now, base] = [json(o.report), json(o.baseline)];
    for (const r of [now, base]) if (reportProblem(r)) fail("drift", reportProblem(r));
    const list = regressions(now, base);
    console.log(pretty(list));
    return list.length ? EXIT.failed : EXIT.ok;
  }
  process.stdout.write(USAGE);
  return EXIT.usage;
}

try { process.exitCode = await main(process.argv.slice(2)); } catch (e) {
  // The message of a failed program can hold a path or a remote address, so only its kind is shown.
  console.error(e instanceof DsiError ? `${e.kind}: ${e.message}` : `internal: ${e?.code ?? "error"}`);
  process.exitCode = e instanceof DsiError ? e.exit : e?.code?.startsWith?.("ERR_PARSE_ARGS") ? EXIT.usage : EXIT.internal;
}
