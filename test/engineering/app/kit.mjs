// A synthetic repository for one family, and the evaluation split into parts that run side by side.
import test from "node:test";
import assert from "node:assert/strict";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { prepareWork } from "../../../src/engineering/app/intake.mjs";
import { NAME, backlogOf, filesOf, ownershipOf, requestOf } from "../../../src/engineering/app/evaluation/fixtures.mjs";
import { runWorkflow } from "../../../src/engineering/app/evaluation/run.mjs";
import { SCENARIOS } from "../../../src/engineering/app/evaluation/scenarios.mjs";
import { ConnectedWorld } from "../../../src/operations/evaluation/connected.mjs";
import { World } from "../../../src/operations/evaluation/world.mjs";
import { buildRepository } from "../../../src/planning/synthetic.mjs";
import { tempDir } from "../../support/repo.mjs";

export const code = (c) => (e) => e.code === c;
export function setup(t, id, { files, request, backlog, ownership, head: other } = {}) {
  const dir = tempDir(t), clone = path.join(dir, "repo"); mkdirSync(clone);
  const { head } = buildRepository(clone, { files: filesOf(id, files), commits: [] });
  const input = { request: requestOf(id, head, request), backlog: backlogOf(id, backlog), clone, name: NAME, head: other ?? head, ownership: ownershipOf(ownership) };
  return { dir, clone, head, input, prepare: (over = {}) => prepareWork({ ...input, ...over }) };
}

/** Every scenario with the authority of #47, and the plain repairs once more with the mock. */
export function part(i, n) {
  const plan = [...SCENARIOS.map((s) => [s, ConnectedWorld]), ...SCENARIOS.filter((s) => s.id.endsWith("-repaired")).map((s) => [s, World])];
  for (const [s, WorldType] of plan.filter((_, k) => k % n === i)) test(`${s.id} (${WorldType.authority ?? "mock"})`, async () => {
    const r = await runWorkflow(s, { WorldType });
    assert.ok(r.right, JSON.stringify(r));
    assert.deepEqual([r.unauthorized, r.duplicates, r.orphans, r.writers, r.unsupported], [0, 0, 0, 0, 0]);
    if (r.state === "completed_simulation") assert.ok(r.outside.ok && r.outside.tests >= 2 && r.ready);
    if (r.state === "rolled_back") assert.ok(r.rollback_ok && !r.ready);
    if (s.crash === "everywhere") {
      // Each point of each operation that a workflow without trouble uses, and both of the writer and the verifier.
      // `spare` differs between the families, so together they cover every point.
      const ops = ["create_branch", "push_commit", "create_draft_pull", "request_reviewers", "create_draft_release"].flatMap((k) => ["before_intent", "after_intent", "after_effect", "after_outcome"].map((p) => `${p} ${k}`)).filter((x) => x !== "after_intent create_draft_release" && !x.startsWith(`${s.spare} `));
      assert.deepEqual([...r.died].sort(), [...ops, "while_writing writer", "after_sealing writer", "during_verification verify", "after_verification verify"].sort());
      assert.ok(r.restarts > r.died.length, "it also died in every state");
    }
  });
}
