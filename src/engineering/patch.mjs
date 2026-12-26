// Line edits, minimal patches and the limits a patch must respect.
import { compare, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { inScope } from "../contracts/index.mjs";
import { restricted } from "./restricted.mjs";

const split = (text) => (text === "" ? [] : text.split(/(?<=\n)/));

/** Changed regions between two texts: [{ from, to, lines }] replaces base lines [from, to) with `lines`. */
export function hunks(before, after) {
  const [a, b] = [split(before), split(after)];
  let s = 0;
  while (s < a.length && s < b.length && a[s] === b[s]) s++;
  let e = 0;
  while (e < a.length - s && e < b.length - s && a[a.length - 1 - e] === b[b.length - 1 - e]) e++;
  const [x, y] = [a.slice(s, a.length - e), b.slice(s, b.length - e)];
  if (x.length * y.length > 4_000_000) return [{ from: s, to: s + x.length, lines: y }];
  // Longest common subsequence of the middle part.
  const w = y.length + 1;
  const t = new Uint32Array((x.length + 1) * w);
  for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--) t[i * w + j] = x[i] === y[j] ? t[(i + 1) * w + j + 1] + 1 : Math.max(t[(i + 1) * w + j], t[i * w + j + 1]);
  const out = [];
  for (let i = 0, j = 0; i < x.length || j < y.length;) {
    if (i < x.length && j < y.length && x[i] === y[j]) { i++; j++; continue; }
    const h = { from: s + i, to: s + i, lines: [] };
    while ((i < x.length || j < y.length) && !(i < x.length && j < y.length && x[i] === y[j])) {
      if (j >= y.length || (i < x.length && t[(i + 1) * w + j] >= t[i * w + j + 1])) i++; else h.lines.push(y[j++]);
    }
    h.to = s + i;
    out.push(h);
  }
  return out;
}

export function applyHunks(before, list) {
  const lines = split(before);
  let at = 0;
  let out = "";
  for (const h of [...list].sort((p, q) => p.from - q.from || p.to - q.to)) {
    if (h.from < at) fail("usage", "overlapping_hunks");
    out += lines.slice(at, h.from).join("") + h.lines.join("");
    at = h.to;
  }
  return out + lines.slice(at).join("");
}

/** Unified diff that `git apply` accepts. */
export function unified(path, before, after, context = 3) {
  const a = split(before ?? "");
  const list = hunks(before ?? "", after);
  if (!list.length) return "";
  const groups = [];
  for (const h of list) { const g = groups.at(-1); if (g && h.from - g.at(-1).to <= context * 2) g.push(h); else groups.push([h]); }
  const put = (sign, l) => (l.endsWith("\n") ? sign + l : `${sign}${l}\n\\ No newline at end of file\n`);
  let out = before === null ? `diff --git a/${path} b/${path}\nnew file mode 100644\n--- /dev/null\n+++ b/${path}\n` : `diff --git a/${path} b/${path}\n--- a/${path}\n+++ b/${path}\n`;
  let shift = 0;
  for (const g of groups) {
    const from = Math.max(0, g[0].from - context);
    const to = Math.min(a.length, g.at(-1).to + context);
    let body = "";
    let at = from;
    let added = 0;
    let removed = 0;
    for (const h of g) {
      for (; at < h.from; at++) body += put(" ", a[at]);
      for (; at < h.to; at++, removed++) body += put("-", a[at]);
      for (const l of h.lines) { body += put("+", l); added++; }
    }
    for (; at < to; at++) body += put(" ", a[at]);
    const [oldN, newN] = [to - from, to - from + added - removed];
    out += `@@ -${oldN ? from + 1 : from},${oldN} +${newN ? from + shift + 1 : from + shift},${newN} @@\n${body}`;
    shift += added - removed;
  }
  return out;
}

/** Added plus removed lines. */
export const changedLines = (before, after) => hunks(before ?? "", after).reduce((n, h) => n + (h.to - h.from) + h.lines.length, 0);

/** Files that decide whether a patch is good. A patch that touches one of them could approve itself. */
const VERIFIER = [/(?:^|\/)(?:test|tests|__tests__)\//, /\.(?:test|spec)\.[cm]?[jt]sx?$/, /^\.github\//, /(?:^|\/)package(?:-lock)?\.json$/, /(?:^|\/)\.npmrc$/, /(?:^|\/)eslint\.config\./, /^contracts\//,
  /(?:^|\/)(?:tsconfig[^/]*|jsconfig)\.json$/, /(?:^|\/)(?:vitest|vite|jest|mocha|playwright|babel|c8|nyc)\.config\./, /(?:^|\/)\.(?:eslintrc|mocharc|babelrc|c8rc|nycrc)(?:\.|$)/, /(?:^|\/)(?:fixtures?|__snapshots__)\//, /^scripts\/(?:check|test|verify|lint|ci)\b/].map((re) => new RegExp(re, "i"));
export const isVerifier = (path) => VERIFIER.some((re) => re.test(path));

/** Starts the question that belongs to every patch. No list of checks shows that nothing else changed, so somebody must read the change. */
export const WHOLE = "Did you read the whole change?";
/** @param edges of the code index, to name the files that use the changed ones. Empty when nobody has an index */
export function wholeChange({ patch, edges = [] }) {
  const changed = patch.files.map((f) => f.path).filter((p) => !isVerifier(p)), users = [...new Set(edges.filter((e) => changed.includes(e.to?.path) && !changed.includes(e.from.path) && !isVerifier(e.from.path)).map((e) => e.from.path))].sort(compare);
  const some = (l) => `${l.slice(0, 5).join(", ")}${l.length > 5 ? ` and ${l.length - 5} more` : ""}`;
  return `${WHOLE} It is in ${changed.length ? some(changed) : "test files only"}. ${users.length ? `${some(users)} ${users.length > 1 ? "use" : "uses"} it and ${users.length > 1 ? "were" : "was"} not compared with the old code. ` : ""}Checks and tests cannot show that nothing else changed.`;
}

/** @param changes Map path → new text. @returns the patch document. Its digest names these exact bytes. */
export function makePatch({ repo, base, tree, changes }) {
  for (const [p, after] of changes) {
    if (/(?:^|\/)\.{0,2}(?:\/|$)|[\u0000-\u001f\u007f\\]/.test(p)) fail("refused", "patch_path_unclear");
    // Without a text the file would go away. A patch here can only change or add files, so a rename is refused as well.
    if (typeof after !== "string" && (after !== undefined || tree.files.has(p))) fail("refused", "patch_deletes_a_file");
  }
  const files = [...changes].filter(([p, after]) => tree.files.get(p) !== after).sort((a, b) => compare(a[0], b[0])).map(([path, after]) => {
    const before = tree.files.get(path) ?? null;
    return { path, before_blob: tree.blobs.get(path) ?? null, mode: tree.modes.get(path) ?? "100644", after, changed_lines: changedLines(before, after), diff: unified(path, before, after) };
  });
  return { schema: "dsi.patch.v1", repo, base_sha: base, files };
}
export const patchDigest = (patch) => digest(patch);
/** The same change as the independent verifier of #18 takes it: complete files on a pinned base. */
export const candidateOf = (patch) => ({ repo: patch.repo, base_sha: patch.base_sha, files: patch.files.map((f) => ({ path: f.path, mode: f.mode, content: f.after })) });

/** Reasons to refuse a patch before anything runs. */
export function patchProblems(patch, task, tree) {
  const p = new Set();
  if (patch.base_sha !== task.target.base_sha || patch.repo !== task.target.repo) p.add("patch_for_another_revision");
  if (!patch.files.length) p.add("empty_patch");
  if (patch.files.length > task.budget.max_files) p.add("too_many_files");
  if (patch.files.reduce((n, f) => n + changedLines(tree.files.get(f.path) ?? null, f.after), 0) > task.budget.max_changed_lines) p.add("too_many_lines");
  for (const f of patch.files) {
    if (!inScope(f.path, task.scope.write) || inScope(f.path, task.scope.exclude)) p.add("outside_write_scope");
    if (restricted(f.path)) p.add("restricted_file");
    if (f.before_blob !== (tree.blobs.get(f.path) ?? null)) p.add("stale_file");
    if (f.mode !== (tree.modes.get(f.path) ?? "100644")) p.add("changes_file_mode");
    if (f.diff !== unified(f.path, tree.files.get(f.path) ?? null, f.after)) p.add("diff_does_not_match_content");
    // A new regression test is allowed. A change to anything that already judges the code is not.
    if (isVerifier(f.path) && !(f.before_blob === null && /(?:^|\/)tests?\//.test(f.path))) p.add("edit_to_verifier");
  }
  return [...p].sort(compare);
}
export function patched(tree, patch) {
  const files = new Map(tree.files);
  for (const f of patch.files) files.set(f.path, f.after);
  return files;
}
