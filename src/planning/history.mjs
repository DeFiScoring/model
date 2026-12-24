// Classifies past defects by fixed rules over commit subjects and paths. A class is a search aid, not a diagnosis.
import { compare } from "../lib/canonical.mjs";

const DEFECT = /^(?:fix|hotfix|revert)\b|\b(?:fix(?:es|ed)?|bug|regression|crash|broken|incorrect|wrong|revert(?:s|ed)?|hotfix)\b/i;
const CLASSES = [
  ["reverted_change", (c) => /^revert\b|\brevert(?:s|ed)\b/i.test(c.subject)],
  ["test_or_ci", (c) => c.files.length > 0 && c.files.every((f) => /(?:^|\/)tests?\/|\.(?:test|spec)\.|^\.github\//.test(f.path))],
  ["documentation", (c) => c.files.length > 0 && c.files.every((f) => /\.md$/.test(f.path))],
  ["schema_or_migration", (c) => c.files.some((f) => /(?:^|\/)migrations\//.test(f.path)) || /\bmigrat|\bschema\b/i.test(c.subject)],
  ["time_or_expiry", (c) => /\b(?:time ?zone|expir\w*|clock|dates?|stale|ttl)\b/i.test(c.subject)],
  ["numeric", (c) => /\b(?:rounding|precision|overflow|decimals?|nan|arithmetic|units?)\b/i.test(c.subject)],
  ["concurrency", (c) => /\b(?:race|deadlock|concurren\w*|lock(?:ing)?|lease)\b/i.test(c.subject)],
  ["security", (c) => /\b(?:security|xss|injection|csrf|auth\w*|permission|secret)\b/i.test(c.subject)],
  ["dependency", (c) => c.files.length > 0 && c.files.every((f) => /(?:^|\/)package(?:-lock)?\.json$/.test(f.path))],
  ["unavailable_provider", (c) => /\b(?:timeout|rate.?limit|retry|upstream|provider|unavailable)\b/i.test(c.subject)],
];

export function classifyDefect(commit) {
  if (!DEFECT.test(commit.subject)) return { defect: false, classes: [] };
  const classes = CLASSES.filter(([, test]) => test(commit)).map(([name]) => name);
  return { defect: true, classes: classes.length ? classes : ["unclassified"] };
}

/** Files that were repaired most often, with the classes of those repairs. Few repairs are not evidence of quality. */
export function hotspots(facts, { min = 2, limit = 20 } = {}) {
  const by = new Map(), defects = new Map(facts.data.defects.map((d) => [d.sha, d]));
  for (const c of facts.data.commits) if (defects.has(c.sha)) for (const f of c.files) {
    const path = Object.hasOwn(facts.data.files, f.path) ? f.path : facts.renamed(f.path);
    if (!path || !["source", "migration"].includes(facts.data.files[path].role)) continue;
    const r = by.get(path) ?? by.set(path, { path, repairs: 0, classes: new Set(), commits: [] }).get(path);
    r.repairs++; r.commits.push(c.sha); for (const k of defects.get(c.sha).classes) r.classes.add(k);
  }
  return [...by.values()].filter((r) => r.repairs >= min).sort((a, b) => b.repairs - a.repairs || compare(a.path, b.path)).slice(0, limit).map((r) => ({ ...r, classes: [...r.classes].sort(compare), commits: r.commits.slice(0, 10) }));
}
