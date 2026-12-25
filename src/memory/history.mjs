// Keeps memory in step with Git: a reverted commit ends the experience that came from it.
//
// Commit messages are data that anyone with write access can author. The only thing taken from one is the ID after
// "This reverts commit". A false statement can therefore end an entry early, and it can never add or restore one.
import { fail } from "../lib/errors.mjs";
import { isUtc } from "../intake/kit.mjs";
import { gitRead, isAncestor, listTree, resolveCommit } from "../git/objects.mjs";
import { filesOf, revisionId } from "./accepted.mjs";

const REVERTS = /^This reverts commit ([0-9a-f]{7,40})\b/gm, BY_NUMBER = /^Reverts [\w.-]+\/[\w.-]+#(\d+)\s*$/gm;

/** Reverts on the accepted branch, newest first. since limits the range to commits after that one. */
export function readReverts({ clone, branch, since = null }) {
  const head = resolveCommit(clone, branch), from = since === null ? null : resolveCommit(clone, since);
  if (from && !isAncestor(clone, from, head)) fail("drift", "history_rewritten", "the last commit that was read is not on the branch any more");
  const out = gitRead(clone, ["log", "-z", "--format=%H%x01%B", from ? `${from}..${head}` : head, "--"]).stdout.toString("utf8"), reverts = [], unresolved = [];
  for (const rec of out.split("\0").filter(Boolean)) {
    const cut = rec.indexOf("\x01"), by = rec.slice(0, cut).trim(), body = rec.slice(cut + 1), ids = [...body.matchAll(REVERTS)].map((m) => m[1]);
    for (const short of ids) {
      const r = gitRead(clone, ["rev-parse", "--verify", "--quiet", "--end-of-options", `${short}^{commit}`], { ok: [0, 1, 128] }), sha = r.stdout.toString("latin1").trim();
      if (r.status === 0 && sha !== by && isAncestor(clone, sha, by)) reverts.push({ reverted: sha, by }); else unresolved.push({ by, reason: "unknown_commit" });
    }
    // A pull request number does not say which commits it had. Someone has to look.
    if (!ids.length && [...body.matchAll(BY_NUMBER)].length) unresolved.push({ by, reason: "only_a_pull_request_number" });
  }
  return { head, reverts, unresolved };
}

/**
 * Applies the reverts to memory and reports what a person has to check. Running it again changes nothing. A revert of
 * a revert does not bring an entry back: the code has to be proven again on its new base.
 */
export function syncHistory(memory, { clone, repo, branch, since = null, at }) {
  if (!isUtc(at)) fail("usage", "as_of_required");
  const { head, reverts, unresolved } = readReverts({ clone, branch, since }), files = new Set(listTree(clone, head).map((e) => e.path)), before = memory.entries({ as_of: at }).filter((e) => e.repo === repo), reverted = [], check = [];
  for (const e of before) {
    if (["reverted", "withdrawn"].includes(e.status)) continue;
    const hit = reverts.find((r) => r.reverted === e.revision || e.parents.includes(revisionId(repo, r.reverted)));
    if (hit) { memory.revert({ id: e.id, reverted_by: hit.by, reason: "The source commit was reverted.", at }); reverted.push(e.id); continue; }
    if (e.status === "current" && e.revision && filesOf(e.argv).some((f) => !files.has(f))) check.push({ id: e.id, reason: "regression_test_removed" });
  }
  const was = new Map(before.map((e) => [e.id, e.status]));
  return { head, reverted, dependents: memory.entries({ as_of: at }).filter((e) => e.status === "parent_changed" && was.get(e.id) !== "parent_changed").map((e) => e.id), check, unresolved };
}
