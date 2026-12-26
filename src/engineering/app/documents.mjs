// Finds places in a Markdown file that point to a file which does not exist. It reads nothing on the network.
import path from "node:path";

const LINK = /\]\(([^)\s]+)\)/g, CODE = /`((?:[\w.-]+\/)+[\w.-]+\.[A-Za-z]{1,5})`/g;
/** @param files Map path → text. @returns [{ line, target }] */
export function referenceProblems(files, file) {
  const out = [], known = new Set(files.keys()), dirs = new Set([...known].flatMap((p) => p.split("/").slice(0, -1).map((_, i, all) => all.slice(0, i + 1).join("/"))));
  const exists = (p) => known.has(p) || dirs.has(p.replace(/\/$/, ""));
  let fence = false;
  for (const [i, line] of (files.get(file) ?? "").split("\n").entries()) {
    if (/^\s*(?:```|~~~)/.test(line)) { fence = !fence; continue; }
    if (fence) continue;
    for (const [, to] of line.matchAll(LINK)) { const target = to.split("#")[0]; if (target && !/^[a-z][a-z0-9+.-]*:/i.test(target) && !exists(path.posix.normalize(path.posix.join(path.posix.dirname(file), target)))) out.push({ line: i + 1, target }); }
    for (const [, target] of line.matchAll(CODE)) if (!exists(target)) out.push({ line: i + 1, target });
  }
  return out;
}
