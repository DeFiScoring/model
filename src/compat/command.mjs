import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { digest, pretty } from "../lib/canonical.mjs";
import { buildLock, drift } from "./lock.mjs";
import { importGate } from "./gate.mjs";
import { renderMatrix } from "./render.mjs";

export const name = "compat";
export const summary = "Website compatibility: compat lock|verify|drift|gate [--website DIR] [--rev REV] [PATH...]";

const at = (p) => fileURLToPath(new URL(`../../${p}`, import.meta.url));
const FILES = { map: at("compat/int-map.v1.json"), lock: at("compat/website.lock.json"), reviews: at("compat/reviews.v1.json"), matrix: at("docs/architecture/compatibility-matrix.md") };
const json = (p) => JSON.parse(readFileSync(p, "utf8"));

export function run(argv, io) {
  const { values, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { website: { type: "string" }, rev: { type: "string" } } });
  const [action, ...paths] = positionals;
  const website = () => values.website ?? process.env.DSI_WEBSITE_REPO ?? fail("usage", "website_clone_required", "pass --website DIR or set DSI_WEBSITE_REPO");
  if (action === "lock") {
    const lock = buildLock(website(), json(FILES.map));
    writeFileSync(FILES.lock, pretty(lock));
    writeFileSync(FILES.matrix, renderMatrix(lock));
    io.out(`lock ${digest(lock)}\n`);
    return EXIT.ok;
  }
  if (action === "verify") {
    const lock = buildLock(website(), json(FILES.map));
    const same = pretty(lock) === readFileSync(FILES.lock, "utf8") && renderMatrix(lock) === readFileSync(FILES.matrix, "utf8");
    io.out(`${same ? "reproduced" : "differs"} ${digest(lock)}\n`);
    return same ? EXIT.ok : EXIT.drift;
  }
  if (action === "drift") {
    const d = drift(website(), json(FILES.lock), values.rev ?? fail("usage", "rev_required"));
    io.out(pretty(d));
    return d.changes.length ? EXIT.drift : EXIT.ok;
  }
  if (action === "gate") {
    if (!paths.length) fail("usage", "path_required");
    const lock = json(FILES.lock);
    const driftedPaths = values.rev ? drift(website(), lock, values.rev).changes.map((c) => c.path) : [];
    const results = paths.map((p) => importGate(lock, json(FILES.reviews), p, { at: new Date().toISOString(), driftedPaths }));
    io.out(pretty(results));
    return results.every((r) => r.allowed) ? EXIT.ok : EXIT.refused;
  }
  return fail("usage", "unknown_action", "lock, verify, drift or gate");
}
