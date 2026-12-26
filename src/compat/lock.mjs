// Website compatibility lock. Builds a digest-pinned inventory of upstream interfaces from
// Git objects only. Nothing upstream is imported, executed or copied.
import { fail } from "../lib/errors.mjs";
import { compare, sha256 } from "../lib/canonical.mjs";
import { changedPaths, isAncestor, listTree, mergeBase, readBlobs, resolveCommit } from "../git/objects.mjs";

export const CAPABILITY_COUNT = 72;
export const STATES = Object.freeze(["implemented", "provisional", "unmerged", "missing"]);
const ACCEPTED = new Set(["accepted", "final"]);

export function roleOf(path) {
  if (path.endsWith(".sql")) return "migration";
  if (path.startsWith("tools/intel/contracts/")) return "contract";
  if (path.startsWith("docs/")) return "doc";
  if (path.startsWith("test/")) return "test";
  if (path.startsWith(".github/workflows/")) return "workflow";
  return "module";
}

/** Rejects a map that could hide a gap: duplicate, absent or out-of-range IDs and duplicate paths. */
export function checkMap(map, { count = CAPABILITY_COUNT } = {}) {
  if (map?.schema !== "dsi.compat-map.v1") fail("usage", "bad_map_schema");
  if (!/^[0-9a-f]{40}$/.test(map.product?.baseline ?? "")) fail("usage", "bad_baseline");
  const seen = new Set();
  const issues = new Set();
  for (const c of map.capabilities) {
    if (!/^INT-\d{3}$/.test(c.id)) fail("usage", "bad_capability_id", c.id);
    if (seen.has(c.id)) fail("usage", "duplicate_identifier", c.id);
    if (!Number.isSafeInteger(c.website_issue) || c.website_issue < 1) fail("usage", "bad_website_issue", c.id);
    if (issues.has(c.website_issue)) fail("usage", "duplicate_issue", String(c.website_issue));
    if (!c.artifacts.length || new Set(c.artifacts).size !== c.artifacts.length) fail("usage", "bad_artifacts", c.id);
    seen.add(c.id);
    issues.add(c.website_issue);
  }
  for (let i = 1; i <= count; i++) if (!seen.has(`INT-${String(i).padStart(3, "0")}`)) fail("usage", "missing_identifier", `INT-${String(i).padStart(3, "0")}`);
  if (seen.size !== count) fail("usage", "unexpected_identifier");
  if (new Set(map.pull_requests.map((p) => p.number)).size !== map.pull_requests.length) fail("usage", "duplicate_pull_request");
  if (!["unreviewed", "cleared", "refused"].includes(map.licence?.disposition)) fail("usage", "bad_licence");
  if (new Set(map.related.map((r) => r.path)).size !== map.related.length) fail("usage", "duplicate_related_path");
  for (const x of map.extra_interfaces ?? []) for (const id of x.implemented_by ?? []) if (!seen.has(id)) fail("usage", "unknown_identifier", id);
  return map;
}

const isFile = (e) => e?.type === "blob" && (e.mode === "100644" || e.mode === "100755");

function declaredStatus(text) {
  try {
    const s = JSON.parse(text).status;
    // The lock is public. A status is one word, and anything else in that field stays upstream.
    return s === undefined ? "undeclared" : typeof s === "string" && /^[a-z][a-z0-9_-]{0,40}$/i.test(s) ? s : "unreadable";
  } catch { return "unreadable"; }
}

export function buildLock(repo, map, options) {
  checkMap(map, options);
  const baseline = resolveCommit(repo, map.product.baseline);
  if (baseline !== map.product.baseline) fail("drift", "baseline_mismatch");
  const tree = new Map(listTree(repo, baseline).map((e) => [e.path, e]));

  const pending = map.pull_requests.map((pr) => {
    const head = resolveCommit(repo, pr.head);
    if (isAncestor(repo, head, baseline)) return { number: pr.number, head, merged: true, changed: new Map() };
    const base = mergeBase(repo, head, baseline);
    if (!base) fail("drift", "unrelated_pull_request", String(pr.number));
    const headTree = new Map(listTree(repo, head).map((e) => [e.path, e]));
    const changed = new Map();
    for (const c of changedPaths(repo, base, head)) {
      const e = headTree.get(c.path);
      if (e?.oid !== tree.get(c.path)?.oid) changed.set(c.path, isFile(e) ? e.oid : null);
    }
    return { number: pr.number, head, merged: false, changed };
  });

  const paths = [...new Set([...map.capabilities.flatMap((c) => c.artifacts), ...map.related.map((r) => r.path)])].sort(compare);
  const blobs = readBlobs(repo, paths.map((p) => tree.get(p)).filter(isFile).map((e) => e.oid));
  const artifacts = {};
  for (const p of paths) {
    const e = tree.get(p);
    const prs = pending.filter((pr) => pr.changed.has(p)).map((pr) => pr.number).sort((a, b) => a - b);
    const row = { role: roleOf(p), pending_prs: prs };
    if (isFile(e)) {
      const bytes = blobs.get(e.oid);
      Object.assign(row, { presence: "present", blob: e.oid, sha256: sha256(bytes), bytes: bytes.length });
      if (row.role === "contract") row.declared_status = declaredStatus(bytes.toString("utf8"));
    } else {
      // A pull request that only deletes the path, or makes it a link, brings no file.
      row.presence = pending.some((pr) => pr.changed.get(p)) ? "unmerged" : e ? "unsupported" : "missing";
    }
    artifacts[p] = row;
  }

  const capabilities = map.capabilities.map((c) => {
    const rows = c.artifacts.map((p) => ({ path: p, ...artifacts[p] }));
    const present = rows.filter((r) => r.presence === "present");
    const code = present.filter((r) => r.role !== "doc" && r.role !== "test");
    const statuses = [...new Set(present.filter((r) => r.role === "contract").map((r) => r.declared_status))].sort(compare);
    const gaps = rows.filter((r) => r.presence !== "present").map((r) => `${r.presence}: ${r.path}`);
    if (!rows.some((r) => r.role === "test")) gaps.push("no dedicated upstream test identified");
    if (!rows.some((r) => r.role === "contract")) gaps.push("no dedicated upstream contract file identified");
    let state;
    if (!code.length) state = rows.some((r) => r.presence === "unmerged") ? "unmerged" : "missing";
    else state = !gaps.length && statuses.length && statuses.every((s) => ACCEPTED.has(s)) ? "implemented" : "provisional";
    return {
      id: c.id, website_issue: c.website_issue, title: c.title, title_source: c.title_source, state,
      code_and_test_on_main: code.length > 0 && present.some((r) => r.role === "test"),
      artifacts: [...c.artifacts].sort(compare), declared_statuses: statuses,
      pending_prs: [...new Set(rows.flatMap((r) => r.pending_prs))].sort((a, b) => a - b),
      consumers: [...c.consumers].sort((a, b) => a - b), gaps: [...gaps, ...(c.known_gaps ?? [])],
    };
  }).sort((a, b) => compare(a.id, b.id));

  return {
    schema: "dsi.compat-lock.v1",
    product: { repo: map.product.repo, commit: baseline },
    pull_requests: pending.map((p) => ({ number: p.number, head: p.head, merged: p.merged })).sort((a, b) => a.number - b.number),
    licence: map.licence,
    capabilities,
    extra_interfaces: map.extra_interfaces ?? [],
    related: map.related.map((r) => ({ path: r.path, consumers: [...r.consumers].sort((a, b) => a - b) })).sort((a, b) => compare(a.path, b.path)),
    artifacts,
  };
}

/** Compares locked artifacts with another revision. Only capabilities that use a changed path are affected. */
export function drift(repo, lock, rev) {
  const commit = resolveCommit(repo, rev);
  const tree = new Map(listTree(repo, commit).map((e) => [e.path, e]));
  const changes = [];
  for (const [p, a] of Object.entries(lock.artifacts)) {
    const now = tree.get(p);
    if (a.presence === "present") {
      if (!isFile(now)) changes.push({ path: p, change: "removed" });
      else if (now.oid !== a.blob) changes.push({ path: p, change: "modified" });
    } else if (isFile(now)) changes.push({ path: p, change: "added" });
  }
  changes.sort((x, y) => compare(x.path, y.path));
  const hit = new Set(changes.map((c) => c.path));
  return {
    from: lock.product.commit, to: commit, changes,
    capabilities: lock.capabilities.filter((c) => c.artifacts.some((p) => hit.has(p))).map((c) => c.id),
    consumers: [...new Set([...lock.capabilities.filter((c) => c.artifacts.some((p) => hit.has(p))).flatMap((c) => c.consumers), ...lock.related.filter((r) => hit.has(r.path)).flatMap((r) => r.consumers)])].sort((a, b) => a - b),
  };
}
