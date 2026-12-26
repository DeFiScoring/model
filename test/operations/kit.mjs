// Shared set-up: one world, one ledger in a temporary directory, one engine.
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { Ledger } from "../../src/operations/ledger.mjs";
import { Engine } from "../../src/operations/workflow.mjs";
import { REQUIRED, TREE, World } from "../../src/operations/evaluation/world.mjs";

export function setup(t, script = {}, seed = 0, WorldType = World) {
  const root = mkdtempSync(path.join(tmpdir(), "dsi-operations-test-"));
  const at = { dir: path.join(root, "ledger"), anchorDir: path.join(root, "anchor") };
  const world = new WorldType({ id: "kit", ...script }, seed);
  const open = [];
  const ledger = () => { const l = new Ledger({ ...at, authority: world.authority }); open.push(l); return l; };
  const engine = (l, extra = {}) => new Engine({ ledger: l, transport: world.github, authority: world.authority, clock: world.clock, actor: world.engineActor, holder: "worker.1", tools: world.tools, registry: world.registry, required: REQUIRED, ownership: world.ownership, tree: TREE, ...extra });
  t.after(() => { for (const l of open) try { l.close(); } catch { /* already closed */ } world.close?.(); rmSync(root, { recursive: true, force: true }); });
  const start = (e) => { e.start(world.wf, { task: world.task, issue: 7, dependencies: [3, 4], author: world.author, author_person: "wes" }); return world.wf; };
  /** Steps until the workflow is in `state`. People and CI answer as the script says. */
  const until = async (e, state) => {
    for (let i = 0; i < 100; i++) {
      const v = e.ledger.view(world.wf);
      if (v.state === state) return v;
      if (v.state === "review_requested") world.review(v);
      if (v.state === "ci_pending") world.ci(v);
      const r = await e.step(world.wf);
      if (r.status === "waiting") world.clock.advance(1_800_000);
      if (r.status === "stopped" && r.state !== state) throw new Error(`stopped in ${r.state}: ${e.ledger.view(world.wf).reason}`);
    }
    throw new Error("state_not_reached");
  };
  return { at, root, world, wf: world.wf, ledger, engine, start, until };
}
