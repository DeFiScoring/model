import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { digest, pretty } from "../lib/canonical.mjs";
import { buildLock, drift } from "./lock.mjs";
import { importGate } from "./gate.mjs";
import { renderMatrix } from "./render.mjs";

export const name = "compat";
export const summary = "Website compatibility: compat lock|verify|drift|gate [--website DIR] [--rev REV] [PATH...]. gate allows a file only with --rev";

const at = (p) => fileURLToPath(new URL(`../../${p}`, import.meta.url));
const FILES = { map: at("compat/int-map.v1.json"), lock: at("compat/website.lock.json"), reviews: at("compat/reviews.v1.json"), matrix: at("docs/architecture/compatibility-matrix.md") };
const json = (p) => JSON.parse(readFileSync(p, "utf8"));

/** where: other files and options of the lock, for tests. */
export function run(argv, io, { files = FILES, options } = {}) {
  const { values, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { website: { type: "string" }, rev: { type: "string", multiple: true } } });
  // Of two revisions the last one would win without a word.
  if (values.rev?.length > 1) fail("usage", "one_revision_only");
  const rev = values.rev?.[0];
  const [action, ...paths] = positionals;
  const website = () => values.website ?? process.env.DSI_WEBSITE_REPO ?? fail("usage", "website_clone_required", "pass --website DIR or set DSI_WEBSITE_REPO");
  if (action === "lock") {
    const lock = buildLock(website(), json(files.map), options);
    writeFileSync(files.lock, pretty(lock));
    writeFileSync(files.matrix, renderMatrix(lock));
    io.out(`lock ${digest(lock)}\n`);
    return EXIT.ok;
  }
  if (action === "verify") {
    const lock = buildLock(website(), json(files.map), options);
    const same = pretty(lock) === readFileSync(files.lock, "utf8") && renderMatrix(lock) === readFileSync(files.matrix, "utf8");
    io.out(`${same ? "reproduced" : "differs"} ${digest(lock)}\n`);
    return same ? EXIT.ok : EXIT.drift;
  }
  if (action === "drift") {
    const d = drift(website(), json(files.lock), rev ?? fail("usage", "rev_required"));
    io.out(pretty(d));
    return d.changes.length ? EXIT.drift : EXIT.ok;
  }
  if (action === "gate") {
    if (!paths.length) fail("usage", "path_required");
    const lock = json(files.lock);
    const compared = rev ? drift(website(), lock, rev) : null, driftedPaths = compared?.changes.map((c) => c.path) ?? null, reviews = json(files.reviews);
    const results = paths.map((p) => ({ ...importGate(lock, reviews, p, { at: new Date().toISOString(), driftedPaths }), locked_commit: lock.product.commit, compared_commit: compared?.to ?? null }));
    io.out(pretty(results));
    return results.every((r) => r.allowed) ? EXIT.ok : EXIT.refused;
  }
  return fail("usage", "unknown_action", "lock, verify, drift or gate");
}
