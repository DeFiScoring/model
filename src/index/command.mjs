import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { pretty } from "../lib/canonical.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { resolveCommit } from "../git/objects.mjs";
import { buildIndex, updateIndex } from "./index.mjs";
import { cite, findSymbols, impact } from "./query.mjs";
import { measure } from "./measure.mjs";
import { loadIndex, saveIndex } from "./store.mjs";

export const name = "index";
export const summary = "Code index: index build|update|find|impact|cite|measure --repo DIR --name OWNER/REPO --rev REV [--from REV] [TARGET...]";

export function run(argv, io) {
  const { values: v, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { repo: { type: "string" }, name: { type: "string" }, rev: { type: "string" }, from: { type: "string" }, confidence: { type: "string" } } });
  const [action, ...targets] = positionals;
  if (!["build", "update", "find", "impact", "cite", "measure"].includes(action)) fail("usage", "unknown_action", "build, update, find, impact, cite or measure");
  for (const k of ["repo", "name", "rev"]) if (!v[k]) fail("usage", `${k}_required`);
  const dir = storeDir("code-index");
  const commit = resolveCommit(v.repo, v.rev);
  if (action === "build" || action === "update") {
    const built = action === "build" ? buildIndex({ repo: v.repo, name: v.name, rev: commit })
      : updateIndex(loadIndex(dir, v.name, resolveCommit(v.repo, v.from ?? fail("usage", "from_required"))), { repo: v.repo, rev: commit });
    saveIndex(dir, built);
    const reasons = {};
    for (const u of built.index.unresolved) reasons[`${u.type}:${u.reason}`] = (reasons[`${u.type}:${u.reason}`] ?? 0) + 1;
    io.out(pretty({ commit, digest: built.digest, ...built.stats, symbols: built.index.symbols.length, edges: built.index.edges.length, unresolved: reasons, ...(built.delta ? { delta: built.delta } : {}) }));
    return EXIT.ok;
  }
  const { index } = loadIndex(dir, v.name, commit);
  if (action !== "measure" && !targets.length) fail("usage", "target_required");
  if (action === "find") {
    const hits = targets.flatMap((t) => findSymbols(index, t)).map((s) => ({ ...s, citation: cite(v.repo, index, s.path, s.span) }));
    io.out(pretty({ commit, symbols: hits }));
    return hits.length ? EXIT.ok : EXIT.abstained;
  }
  if (action === "impact") {
    const min = v.confidence === undefined ? 0.3 : Number(v.confidence);
    if (!(min >= 0 && min <= 1)) fail("usage", "bad_confidence");
    io.out(pretty(impact(index, targets, { minConfidence: min })));
    return EXIT.ok;
  }
  if (action === "cite") {
    io.out(pretty(targets.map((t) => {
      const m = /^(.+):(\d+)-(\d+)$/.exec(t) ?? fail("usage", "bad_target", "use PATH:START-END in bytes");
      return cite(v.repo, index, m[1], { start: Number(m[2]), end: Number(m[3]) });
    })));
    return EXIT.ok;
  }
  if (targets.length !== 1) fail("usage", "slices_file_required");
  io.out(pretty(measure(index, JSON.parse(readFileSync(targets[0], "utf8")))));
  return EXIT.ok;
}
