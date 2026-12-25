// The complete list of effects that a workflow can ask for. Merge, push with force, publish, deploy and permission
// changes are not here, and there is no way to add one at run time.
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

/**
 * repeat: what a second send does on GitHub, which knows no idempotency keys.
 *   "refused"  the service rejects it, because the name is taken or the expected head has moved
 *   "same"     it ends in the same state
 *   "adds"     it makes a second object. Such an operation is never sent again after an unclear reply
 * reversed_by, reverses: the operation that undoes it. residue: it stays visible after a rollback and is listed there.
 */
export const OPERATIONS = Object.freeze({
  create_branch: { repeat: "refused", args: ["branch", "sha"], reversed_by: "delete_branch" },
  push_commit: { repeat: "refused", args: ["branch", "expected_head", "sha", "patch_digest", "files"] },
  create_draft_pull: { repeat: "refused", args: ["branch", "base", "title", "body"], reversed_by: "close_pull" },
  request_reviewers: { repeat: "same", args: ["pull", "reviewers"], residue: true },
  create_comment: { repeat: "adds", args: ["pull", "body"], residue: true },
  rerun_checks: { repeat: "adds", args: ["sha", "after_attempt"], residue: true },
  create_draft_release: { repeat: "adds", args: ["tag", "sha", "body"], reversed_by: "delete_draft_release" },
  delete_draft_release: { repeat: "same", args: ["release"], reverses: ["create_draft_release"] },
  close_pull: { repeat: "same", args: ["pull"], reverses: ["create_draft_pull"] },
  delete_branch: { repeat: "refused", args: ["branch", "expected_head"], reverses: ["create_branch"] },
});
for (const o of Object.values(OPERATIONS)) Object.freeze(o);

/** After this time a request that timed out can no longer arrive. An assumption about the service, stated in the guide. */
export const SETTLED_MS = 150_000;

/** The same request always has the same key, on every machine and after every restart. */
export function operationKey(workflow, kind, args) {
  const spec = Object.hasOwn(OPERATIONS, kind) ? OPERATIONS[kind] : fail("refused", "operation_disabled");
  if (Object.keys(args).length !== spec.args.length || spec.args.some((a) => args[a] === undefined)) fail("usage", "operation_arguments");
  return digest({ schema: "dsi.operation.v1", workflow, kind, args });
}
/** Written into the visible text of a pull request, comment or release, so that a lost reply can be cleared up by looking. */
export const marker = (workflow, key) => `dsi-operation: ${workflow} ${key}`;
