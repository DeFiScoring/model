import { isAncestor, resolveCommit } from "../git/objects.mjs";

/** Whether `good` is a strict ancestor of `base`. Only then can their difference hold the cause. */
export function ancestorCheck(repo, good, base) {
  const g = resolveCommit(repo, good);
  return g !== base && isAncestor(repo, g, base);
}
