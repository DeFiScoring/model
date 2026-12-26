// The dependency graph of the open pull requests, and a manifest that pins every commit in it.
// Pure functions: the caller supplies the pull requests, the branch tips and an ancestry check.
import { compare, digest } from "../../../src/lib/canonical.mjs";
import { fail } from "../../../src/lib/errors.mjs";

const OID = /^[0-9a-f]{40}$/;
const REF = /^(?!-)(?!.*\.\.)[\w./-]{1,200}$/;
export const MANIFEST_SCHEMA = "dsi.stack-manifest.v1";

/** GitHub pull requests as the REST API returns them, reduced to the fields that matter here. Titles and bodies are left out. */
export const fromGitHub = (pulls) => pulls.map((p) => ({ number: p.number, state: p.state, repo: p.head.repo?.full_name ?? null, head: p.head.ref, tip: p.head.sha, base: p.base.ref }));

/** Lowest number first among the pull requests whose dependencies are done, so the order does not depend on the input order. */
export function topological(nodes, { last = false } = {}) {
  const left = new Map(nodes.map((n) => [n.number, n]));
  const done = new Set();
  const order = [];
  while (left.size) {
    const ready = [...left.values()].filter((n) => n.depends_on.every((d) => done.has(d))).map((n) => n.number).sort((a, b) => a - b);
    if (!ready.length) fail("refused", "dependency_cycle", [...left.keys()].sort((a, b) => a - b).join(","));
    const next = last ? ready.at(-1) : ready[0];
    order.push(next);
    done.add(next);
    left.delete(next);
  }
  return order;
}

/** Every pull request below this one. */
export function below(nodes, number) {
  const by = new Map(nodes.map((n) => [n.number, n]));
  const seen = new Set();
  const visit = (n) => { for (const d of by.get(n).depends_on) if (!seen.has(d)) { seen.add(d); visit(d); } };
  visit(number);
  return seen;
}

/**
 * @param pulls   [{ number, state, repo, head, tip, base }]
 * @param tips    Map from branch name to commit, read from the remote itself
 * @param isAncestor (older, newer) → boolean
 * @param only    a subset of numbers. Everything below them is added, and the scope becomes "partial"
 */
export function buildManifest({ repo, root, pulls, tips, isAncestor, only = null }) {
  const open = pulls.filter((p) => p.state === "open");
  // With no open pull request the manifest is the integrated branch alone. Everything a pass needs is then on that branch.
  if (!open.length && only !== null) fail("usage", "unknown_pull_request", only.map((n) => `#${n}`).join());
  if (!OID.test(tips.get(root) ?? "")) fail("drift", "root_branch_missing");
  const heads = new Map();
  const numbers = new Set();
  for (const p of open) {
    if (!Number.isSafeInteger(p.number) || !REF.test(p.head) || !REF.test(p.base) || !OID.test(p.tip)) fail("usage", "bad_pull_request");
    if (numbers.has(p.number)) fail("usage", "duplicate_pull_request", String(p.number));
    numbers.add(p.number);
    // Code from a fork is not run here.
    if (p.repo !== repo) fail("refused", "head_in_another_repository", `#${p.number}`);
    if (heads.has(p.head)) fail("refused", "two_pull_requests_share_a_branch", `#${p.number}`);
    heads.set(p.head, p.number);
  }
  let nodes = open.map((p) => {
    if (!tips.has(p.head)) fail("drift", "branch_deleted", `#${p.number}`);
    if (tips.get(p.head) !== p.tip) fail("drift", "tip_moved", `#${p.number}`);
    const parent = heads.get(p.base) ?? null;
    if (parent === null && p.base !== root) fail("refused", "unknown_base", `#${p.number}`);
    return { number: p.number, head: p.head, tip: p.tip, base: p.base, base_tip: tips.get(p.base), depends_on: parent === null ? [] : [parent] };
  });
  topological(nodes);
  let scope = "all_open";
  if (only !== null) {
    for (const n of only) if (!numbers.has(n)) fail("usage", "unknown_pull_request", `#${n}`);
    const keep = new Set(only.flatMap((n) => [n, ...below(nodes, n)]));
    if (keep.size < nodes.length) scope = "partial";
    nodes = nodes.filter((n) => keep.has(n.number));
  }
  const order = topological(nodes);
  const by = new Map(nodes.map((n) => [n.number, n]));
  for (const n of nodes) {
    n.contains_base_tip = isAncestor(n.base_tip, n.tip);
    // Without the commits the graph would be a guess.
    if (n.contains_base_tip === null) fail("unavailable", "commit_not_fetched", `#${n.number}`);
    // Commits of another pull request that this one carries without declaring it as its base.
    n.undeclared = nodes.filter((o) => o !== n && !below(nodes, n.number).has(o.number) && isAncestor(o.tip, n.tip)).map((o) => o.number).sort((a, b) => a - b);
  }
  const body = { schema: MANIFEST_SCHEMA, repo, root: { ref: root, tip: tips.get(root) }, scope, order, pulls: order.map((n) => by.get(n)) };
  return Object.freeze({ ...body, digest: digest(body) });
}

export function manifestProblem(m) {
  if (m?.schema !== MANIFEST_SCHEMA) return "manifest_schema";
  const { digest: sealed, ...body } = m;
  return digest(body) === sealed ? null : "manifest_changed";
}

/**
 * Why a manifest no longer describes the repository, or an empty list. Any reason makes a report on it invalid.
 * @param isAncestor returns null for a commit that was not fetched. The tip is then called moved, not rewritten.
 */
export function staleReasons(manifest, { pulls, tips, isAncestor }) {
  const problem = manifestProblem(manifest);
  if (problem) return [problem];
  const out = [];
  if (tips.get(manifest.root.ref) !== manifest.root.tip) out.push("root_moved");
  const now = new Map(pulls.filter((p) => p.state === "open").map((p) => [p.number, p]));
  for (const n of manifest.pulls) {
    const p = now.get(n.number);
    if (!p) { out.push(`closed_or_merged:#${n.number}`); continue; }
    if (p.base !== n.base) out.push(`base_changed:#${n.number}`);
    if (p.head !== n.head || p.repo !== manifest.repo) { out.push(`head_changed:#${n.number}`); continue; }
    const tip = tips.get(n.head);
    // GitHub and Git disagree, for example during a push. Neither is believed.
    if (tip === n.tip && p.tip !== tip) out.push(`tip_unclear:#${n.number}`);
    if (tip === undefined) out.push(`branch_deleted:#${n.number}`);
    else if (tip !== n.tip) out.push(`${isAncestor(n.tip, tip) === false ? "tip_rewritten" : "tip_moved"}:#${n.number}`);
  }
  if (manifest.scope === "all_open") for (const n of now.keys()) if (!manifest.order.includes(n)) out.push(`new_pull_request:#${n}`);
  return out.sort(compare);
}
