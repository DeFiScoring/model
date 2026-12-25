import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { gitRead, resolveCommit } from "../git/objects.mjs";
import { pretty } from "../lib/canonical.mjs";
import { DsiError, EXIT, fail } from "../lib/errors.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { switchFile } from "../telemetry/command.mjs";
import { ask, render } from "./ask.mjs";
import { createBackend } from "./backend.mjs";
import { createGitEvidence } from "./evidence.mjs";

export const name = "ask";
export const summary = "Read-only question: ask --revision SHA --release ID|none --path PATH [--as-of T] [--proposal REV] [--backend FILE] [--json] QUESTION";

const utc = (ms) => new Date(ms).toISOString();
export async function run(argv, io, { env = process.env, clock = Date.now, provider } = {}) {
  const { values: v, positionals } = parseArgs({ args: argv, allowPositionals: true, options: {
    revision: { type: "string" }, release: { type: "string" }, "as-of": { type: "string" }, path: { type: "string", multiple: true }, proposal: { type: "string", multiple: true },
    website: { type: "string" }, repo: { type: "string", default: "DeFiScoring/website" }, backend: { type: "string" }, json: { type: "boolean", default: false },
  } });
  const clone = v.website ?? env.DSI_WEBSITE_REPO ?? fail("usage", "website_clone_required", "pass --website DIR or set DSI_WEBSITE_REPO");
  if (!v.revision || !v.release) fail("usage", "revision_and_release_required");
  if (positionals.length !== 1) fail("usage", "one_question_required");
  if (!/^[0-9a-f]{40}$/.test(v.revision) || resolveCommit(clone, v.revision) !== v.revision) fail("drift", "unknown_revision");
  if (v.release !== "none") fail("unavailable", "release_store_not_connected", "research retrieval (#12) is not merged; use --release none");
  const now = utc(clock());
  const source = createGitEvidence({ clone, repo: v.repo, scope: v.path, proposals: (v.proposal ?? []).map((commit) => ({ ref: "proposal", commit })), now });
  const revision_time = utc(Number(gitRead(clone, ["show", "-s", "--format=%ct", v.revision]).stdout.toString().trim()) * 1000);
  let config = null;
  if (v.backend) { try { config = JSON.parse(readFileSync(v.backend, "utf8")); } catch { throw new DsiError("usage", "bad_backend_file"); } }
  const backend = config && createBackend(config, { switch_file: switchFile(env), state_dir: storeDir("attempts", env), provider });
  try {
    const a = await ask({ question: positionals[0], repo: v.repo, revision: v.revision, release: v.release, as_of: v["as-of"] ?? null }, {
      source, infer: backend?.infer ?? null, ctx: { started_at: now, clock: () => utc(clock()), revision_time, environment: { platform: process.platform, runtime: `node ${process.versions.node}`, isolation: "none", network: "unverified" } },
    });
    io.out(v.json ? pretty(a) : render(a));
    return a.status === "answered" ? EXIT.ok : EXIT.abstained;
  } finally { backend?.close(); }
}
