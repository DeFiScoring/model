// Chooses which entries of a commit may be indexed. The decision uses tree metadata only.
import { readFileSync } from "node:fs";
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

export const DEFAULT_POLICY = JSON.parse(readFileSync(new URL("./policy.v1.json", import.meta.url), "utf8"));

export function compilePolicy(policy = DEFAULT_POLICY) {
  if (policy.schema !== "dsi.index-policy.v1") fail("usage", "bad_index_policy");
  const exclude = policy.exclude.map((r) => ({ reason: r.reason, res: r.patterns.map((p) => new RegExp(p, "i")) }));
  const languages = Object.entries(policy.languages).map(([name, p]) => [name, new RegExp(p)]);
  return {
    digest: digest(policy),
    language: (path) => languages.find(([, re]) => re.test(path))?.[0] ?? null,
    /** Returns a reason to leave the entry out, or null. */
    excluded(e) {
      if (!e.validPath) return "path-not-utf8";
      if (e.mode === "120000") return "symlink";
      if (e.type !== "blob") return "submodule";
      if (/(?:^|\/)\.{1,2}(?:\/|$)|[\u0000-\u001f\u007f\\]/.test(e.path)) return "unsafe-path";
      const rule = exclude.find((r) => r.res.some((re) => re.test(e.path)));
      if (rule) return rule.reason;
      if (e.bytes > policy.max_bytes) return "oversize";
      return null;
    },
  };
}

/** Test role from the path. Fixtures are data for tests, so they neither define nor cover product behavior. */
export function roleOf(path) {
  if (/(?:^|\/)(?:fixtures|__fixtures__)\//.test(path)) return "fixture";
  if (/(?:^|\/)(?:test|tests|__tests__)\/(?:lib|support|helpers)\//.test(path)) return "test-support";
  if (/(?:^|\/)(?:test|tests|__tests__)\//.test(path) || /\.(?:test|spec)\.[cm]?[jt]sx?$/.test(path)) return "test";
  if (/(?:^|\/)migrations\/[^/]+\.sql$/.test(path)) return "migration";
  if (/(?:^|\/)(?:adr|adrs|decisions)\//.test(path) && path.endsWith(".md")) return "decision";
  if (path.endsWith(".md")) return "doc";
  return "source";
}
