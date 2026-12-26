// Keeps memory in step with Git: a reverted commit ends the experience that came from it.
//
// Commit messages are data that anyone with write access can author. The only thing taken from one is the ID after
// "This reverts commit". A false statement can therefore end an entry early, and it can never add or restore one.
import { fail } from "../lib/errors.mjs";
import { isUtc } from "../intake/kit.mjs";
import { gitRead, isAncestor, listTree, resolveCommit } from "../git/objects.mjs";

const REVERTS = /^This reverts commits? ([^\n]*)/gim, BY_NUMBER = /^Reverts (?:[\w.-]+\/[\w.-]+)?#(\d+)\s*$/gim;
/** The IDs after "This reverts commit". The text after "reversing" names the other side of a merge. */
const idsIn = (body) => [...body.matchAll(REVERTS)].map((m) => ({ ids: (m[1].split(/reversing/i)[0].match(/\b[0-9a-f]{7,40}\b/gi) ?? []).map((x) => x.toLowerCase()) }));

/** Files that a test command names. */
export const filesOf = (argv) => argv.filter((a) => /^[\w./-]+\.(?:[cm]?[jt]s|py|sol|rs|go)$/.test(a)).map((a) => a.replace(/^\.\//, ""));
/** Names one commit of one repository in the impact map. A revert of that commit then reaches everything built on it. */
export const revisionId = (repo, sha) => `${repo}@${sha}`;

const has = (clone, sha) => gitRead(clone, ["cat-file", "-e", `${sha}^{commit}`], { ok: [0, 1, 128] }).status === 0;
const commitsIn = (clone, range) => new Set(gitRead(clone, ["rev-list", ...range, "--"]).stdout.toString("latin1").split("\n").filter(Boolean));
/**
 * The first revert that undid a part of the change from pre to post, or null. A reverted merge undoes every commit that
 * it brought in. A revert inside the change itself does not count, because the proof was made after it.
 */
export function revertOf(clone, { pre, post }, reverts) {
  const own = commitsIn(clone, [post, `^${pre}`]);
  return reverts.find(({ reverted, by }) => {
    if (own.has(by)) return false;
    if (own.has(reverted)) return true;
    const [, first, ...others] = gitRead(clone, ["rev-list", "--parents", "-n", "1", reverted, "--"]).stdout.toString("latin1").trim().split(" ");
    return others.length > 0 && commitsIn(clone, [reverted, `^${first}`]).has(post);
  }) ?? null;
}

/** Reverts on the accepted branch, newest first. since limits the range to commits after that one. */
export function readReverts({ clone, branch, since = null }) {
  const head = resolveCommit(clone, branch), from = since === null ? null : resolveCommit(clone, since);
  if (from && !isAncestor(clone, from, head)) fail("drift", "history_rewritten", "the last commit that was read is not on the branch any more");
  const out = gitRead(clone, ["log", "-z", "--format=%H%x01%B", from ? `${from}..${head}` : head, "--"]).stdout.toString("utf8"), reverts = [], unresolved = [];
  for (const rec of out.split("\0").filter(Boolean)) {
    const cut = rec.indexOf("\x01"), by = rec.slice(0, cut).trim(), body = rec.slice(cut + 1), said = idsIn(body), ids = said.flatMap((x) => x.ids);
    if (said.some((x) => !x.ids.length)) unresolved.push({ by, reason: "no_commit_id" });
    for (const short of ids) {
      const r = gitRead(clone, ["rev-parse", "--verify", "--quiet", "--end-of-options", `${short}^{commit}`], { ok: [0, 1, 128] }), sha = r.stdout.toString("latin1").trim();
      if (r.status === 0 && sha !== by && isAncestor(clone, sha, by)) reverts.push({ reverted: sha, by }); else unresolved.push({ by, reason: "unknown_commit" });
    }
    // A pull request number does not say which commits it had. Someone has to look.
    if (!said.length && [...body.matchAll(BY_NUMBER)].length) unresolved.push({ by, reason: "only_a_pull_request_number" });
  }
  return { head, reverts, unresolved };
}

/**
 * Applies the reverts to memory and reports what a person has to check. Running it again changes nothing. A revert of
 * a revert does not bring an entry back: the code has to be proven again on its new base.
 * With dry_run, nothing is written, and the result says what would change.
 */
export function syncHistory(memory, { clone, repo, branch, since = null, at, dry_run = false }) {
  if (!isUtc(at)) fail("usage", "as_of_required");
  const { head, reverts, unresolved } = readReverts({ clone, branch, since }), files = new Set(listTree(clone, head).map((e) => e.path)), before = memory.entries({ as_of: at }).filter((e) => e.repo === repo), reverted = [], check = [];
  for (const e of before) {
    if (["reverted", "withdrawn"].includes(e.status)) continue;
    let hit = reverts.find((r) => r.reverted === e.revision || e.parents.includes(revisionId(repo, r.reverted)));
    if (!hit && e.revision) { if (has(clone, e.revision) && has(clone, e.base)) hit = revertOf(clone, { pre: e.base, post: e.revision }, reverts); else check.push({ id: e.id, reason: "source_commit_unknown" }); }
    if (hit) { if (!dry_run) memory.revert({ id: e.id, reverted_by: hit.by, reason: "The source commit was reverted.", at }); reverted.push(e.id); continue; }
    if (e.status === "current" && e.revision && filesOf(e.argv).some((f) => !files.has(f))) check.push({ id: e.id, reason: "regression_test_removed" });
  }
  const was = new Map(before.map((e) => [e.id, e.status]));
  if (dry_run) {
    const gone = new Set(reverted), next = () => before.filter((e) => !gone.has(e.id) && e.status === "current" && e.parents.some((p) => p !== e.supersedes && gone.has(p)));
    for (let more = next(); more.length; more = next()) for (const e of more) gone.add(e.id);
    return { head, reverted, dependents: [...gone].filter((id) => !reverted.includes(id)), check, unresolved };
  }
  return { head, reverted, dependents: memory.entries({ as_of: at }).filter((e) => e.status === "parent_changed" && was.get(e.id) !== "parent_changed").map((e) => e.id), check, unresolved };
}
