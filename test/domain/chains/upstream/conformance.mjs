// Feeds synthetic forks and gaps through the website's own chain interface.
//
//   DSI_WEBSITE_REPO=DIR node test/domain/chains/upstream/conformance.mjs
//
// Reads Git objects at the locked commit and writes nothing to the website.
// Exit 1: a check failed. Exit 2: the run did not happen, which is not a pass.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { runLimited, withPinned } from "../../../../evaluation/network-coverage/upstream/launch.mjs";
import { digest } from "../../../../src/lib/canonical.mjs";

const path = (p) => fileURLToPath(new URL(p, import.meta.url));
export function conformance(repo, lock = JSON.parse(readFileSync(path("./upstream-lock.json"), "utf8"))) {
  const stages = withPinned(repo, lock.commit, lock.files, (dir) => runLimited(path("./child.mjs"), [dir], { read: [dir, path("../tapes.mjs"), path("../../../../src/")] })), kit = stages.flatMap((s) => (s.kit ?? []).map((c) => ({ stage: s.stage, ...c })));
  return { schema: "dsi-chain-conformance/1", commit: lock.commit, lock_digest: digest(lock), checks: kit.length, failed: kit.filter((c) => !c.ok), stages, output_digest: digest(stages) };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const repo = process.env.DSI_WEBSITE_REPO;
  if (!repo) { console.error("not run: set DSI_WEBSITE_REPO to a clone of the website"); process.exit(2); }
  try { const r = conformance(repo); console.log(JSON.stringify({ ...r, stages: r.stages.map((s) => (s.kit ? { ...s, kit: `${s.kit.filter((c) => c.ok).length}/${s.kit.length}` } : s)) }, null, 2)); process.exitCode = r.failed.length ? 1 : 0; } catch (e) { console.error(`not run: ${e.message}`); process.exit(2); }
}
