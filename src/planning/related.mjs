// Ranks the issues that a person should read before new work starts on one. It answers "is this known already?" for one issue.
// Different words for one fault cannot be told from two faults in one place, so nothing here is called a duplicate.
import { fail } from "../lib/errors.mjs";
import { scopeIndex } from "./scopes.mjs";
import { likeness } from "./similar.mjs";
import { words } from "./text.mjs";

export const RELATED = "dsi.related-issues.v1";
/** Strongest first. A shared place counts more than shared words. */
export const REASONS = Object.freeze(["names_the_same_code", "title_describes_the_same_code", "names_connected_code", "similar_words"]);

const namesOf = (x) => new Set([...x.parsed.symbols.map((s) => s.name), ...x.parsed.mentions.map((m) => m.path), ...x.parsed.owned_paths.map((o) => o.path)]);
/** The words inside a name: `ledgerClient` and `src/ledger/client.mjs` are both about "ledger" and "client". One word is too little. */
const insideOf = (name) => words(name.split("/").slice(-2).join(" ").replace(/\.\w+$/, "")).filter((w) => w !== "src");
const pathsOf = (x) => [...x.parsed.mentions, ...x.parsed.owned_paths].map((p) => p.path);

/**
 * Prepares one backlog, then answers for any number of issues.
 * @param facts from readRepository() with a code index, or null. Only an index knows which files are connected.
 * @returns (number, { limit }) → ranked issues with the reason for each. `gaps` says what could not be looked at.
 */
export function relatedIn(snapshot, facts = null) {
  const { issues } = snapshot, names = issues.map(namesOf), inside = names.map((l) => [...l].map(insideOf).filter((w) => new Set(w).size > 1)), titles = issues.map((x) => new Set(words(x.title)));
  const describes = (i, j) => inside[j].some((l) => l.every((w) => titles[i].has(w)));
  const places = scopeIndex(issues.flatMap((x, i) => pathsOf(x).map((p) => [i, p]))), edges = facts?.repo === snapshot.repo ? facts.data.edges : null, alikeTo = likeness(issues);
  return (number, { limit = 5 } = {}) => {
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > 50) fail("usage", "bad_limit", "1 to 50");
    const at = issues.findIndex((x) => x.number === number); if (at < 0) fail("usage", "unknown_issue");
    const me = issues[at], same = new Set(pathsOf(me).flatMap((p) => [...places.near(p)])), next = new Set(), alike = alikeTo(at);
    if (edges) { const mine = new Set(pathsOf(me).flatMap((p) => facts.under(p))); for (const e of edges) { if (mine.has(e.from)) next.add(e.to); if (mine.has(e.to)) next.add(e.from); } }
    const connected = new Set([...next].flatMap((p) => [...places.near(p)]));
    const linked = new Set([...me.parsed.depends_on.map((d) => d.number), ...issues.filter((x) => x.parsed.depends_on.some((d) => d.number === number)).map((x) => x.number)]);
    const rows = issues.flatMap((x, i) => {
      if (i === at) return [];
      const why = same.has(i) || !names[at].isDisjointFrom(names[i]) ? 0 : describes(at, i) || describes(i, at) ? 1 : connected.has(i) ? 2 : alike[i] > 0 ? 3 : null;
      return why === null ? [] : [{ number: x.number, state: x.state, reason: REASONS[why], words: Math.round(alike[i] * 1e4) / 1e4, dependency: linked.has(x.number), tier: Math.max(0, why - 1) }];
    }).sort((a, b) => a.tier - b.tier || b.words - a.words || a.number - b.number);
    const gaps = [...(edges ? [] : ["connected_code_not_supplied"]), ...(snapshot.complete.issues ? [] : ["issues_incomplete"]), ...(names[at].size ? [] : ["issue_names_no_code"])];
    return { schema: RELATED, repo: snapshot.repo, issue: number, status: "unknown", route: "human_review", candidates: rows.slice(0, limit).map(({ tier: _, ...r }) => r), not_shown: Math.max(0, rows.length - limit), gaps };
  };
}
export const relatedIssues = (snapshot, number, { facts = null, limit = 5 } = {}) => relatedIn(snapshot, facts)(number, { limit });
