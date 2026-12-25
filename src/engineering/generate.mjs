// Proposes small repairs without a model and keeps the first one that removes the failure and adds none.
// Each proposal is only a guess until the tests run, so the number of runs is bounded.
import { compare } from "../lib/canonical.mjs";
import { inScope } from "../contracts/index.mjs";
import { failuresOf } from "./failure.mjs";
import { applyHunks, changedLines, hunks, isVerifier } from "./patch.mjs";
import { runTestFile, withReplica } from "./replica.mjs";

const allowed = (path, scope) => inScope(path, scope.write) && !inScope(path, scope.exclude) && !isVerifier(path);

/** Smallest subset that still passes, by delta debugging. One-minimal: no single part can be left out. */
export function minimize(items, passes) {
  let cur = items;
  for (let n = 2; cur.length > 1;) {
    const size = Math.ceil(cur.length / n);
    const chunks = Array.from({ length: Math.ceil(cur.length / size) }, (_, i) => cur.slice(i * size, (i + 1) * size));
    const small = chunks.find((c) => c.length < cur.length && passes(c));
    if (small) { cur = small; n = 2; continue; }
    const rest = chunks.length > 2 ? chunks.map((c) => cur.filter((x) => !c.includes(x))).find(passes) : undefined;
    if (rest) { cur = rest; n = Math.max(2, n - 1); continue; }
    if (n >= cur.length) break;
    n = Math.min(cur.length, n * 2);
  }
  return cur;
}

const SWAPS = [[/ > (?!=)/g, " < "], [/ < (?!=)/g, " > "], [/ > (?!=)/g, " >= "], [/ >= /g, " > "], [/ < (?!=)/g, " <= "], [/ <= /g, " < "], [/ === /g, " !== "], [/ !== /g, " === "], [/ && /g, " || "], [/ \|\| /g, " ?? "], [/ \?\? /g, " || "], [/ \+ 1\b/g, ""], [/ - 1\b/g, ""]];
/** One-token edits of a line. A property that is copied from a differently named one comes first. */
export function lineEdits(line) {
  if (/^\s*(?:\/\/|\*|\/\*)/.test(line)) return [];
  const out = [];
  for (const m of line.matchAll(/\b([A-Za-z_$][\w$]*):\s*([A-Za-z_$][\w$]*\??\.)([A-Za-z_$][\w$]*)\b/g)) if (m[1] !== m[3]) { const at = m.index + m[0].length - m[3].length; out.push({ rule: "property_name", text: line.slice(0, at) + m[1] + line.slice(at + m[3].length) }); }
  for (const [re, to] of SWAPS) for (const m of line.matchAll(re)) out.push({ rule: "operator", text: line.slice(0, m.index) + to + line.slice(m.index + m[0].length) });
  return out;
}

/**
 * @returns { method, changes: Map path → text, runs, reverted }, { method: null, alternatives } when edits pass
 *   but nothing shows which one is meant, or null.
 * `good` is the tree of the last commit where the test passed. It is optional.
 */
export function propose({ name, tree, good = null, testFile, target, suspects, scope, budget, maxRuns = 60 }) {
  let runs = 0;
  const before = new Set(target.base.map((s) => s.digest));
  const tryFiles = (changes) => {
    if (runs >= maxRuns) return false;
    runs++;
    return withReplica(name, new Map([...tree.files, ...changes]), (dir) => {
      const r = runTestFile(dir, testFile);
      const now = failuresOf([r]).map((s) => s.digest);
      return r.state !== "broken" && !now.includes(target.digest) && now.every((d) => before.has(d)) && r.tests.some((t) => t.name === target.test && t.state === "passed");
    });
  };
  const fits = (changes) => changes.size <= budget.max_files && [...changes].reduce((n, [p, after]) => n + changedLines(tree.files.get(p), after), 0) <= budget.max_changed_lines;

  if (good) {
    const parts = [];
    for (const path of [...tree.files.keys()].sort(compare)) {
      const old = good.files.get(path);
      if (old === undefined || old === tree.files.get(path) || !allowed(path, scope)) continue;
      for (const h of hunks(tree.files.get(path), old)) parts.push({ path, h });
    }
    const build = (list) => { const by = new Map(); for (const { path, h } of list) (by.get(path) ?? by.set(path, []).get(path)).push(h); return new Map([...by].map(([p, hs]) => [p, applyHunks(tree.files.get(p), hs)])); };
    const passes = (list) => tryFiles(build(list));
    if (parts.length && passes(parts)) {
      const least = minimize(parts, passes);
      const changes = build(least);
      if (fits(changes)) return { method: "revert_minimal_hunks", changes, runs, reverted: { kept: least.length, of: parts.length } };
    }
  }
  const seen = new Set();
  const queue = [];
  suspects.forEach((s, rank) => {
    if (!allowed(s.path, scope)) return;
    const lines = tree.files.get(s.path).split(/(?<=\n)/);
    for (let i = s.line - 1; i < s.end_line; i++) for (const e of lineEdits(lines[i])) {
      const key = `${s.path}\0${i}\0${e.text}`;
      if (seen.has(key)) continue;
      seen.add(key);
      queue.push({ path: s.path, i, ...e, order: (e.rule === "property_name" ? 0 : 100) + rank });
    }
  });
  queue.sort((a, b) => a.order - b.order || compare(a.path, b.path) || a.i - b.i);
  // An operator edit carries no sign of intent and can fit the test by chance, so it is only ever listed for a
  // person. A property that takes the value of its own name does carry one, if no other edit passes.
  const passing = [];
  for (const q of queue) {
    const changes = new Map([[q.path, applyHunks(tree.files.get(q.path), [{ from: q.i, to: q.i + 1, lines: [q.text] }])]]);
    if (fits(changes) && tryFiles(changes)) passing.push({ method: `template_${q.rule}`, changes });
    if (passing.length === 5) break;
  }
  if (!passing.length) return null;
  const complete = runs < maxRuns;
  return passing.length === 1 && passing[0].method === "template_property_name" ? { ...passing[0], runs, reverted: null, complete } : { method: null, alternatives: passing, runs };
}
