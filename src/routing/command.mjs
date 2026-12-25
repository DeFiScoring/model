import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { pretty } from "../lib/canonical.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { createRouter } from "./router.mjs";

export const name = "route";
export const summary = "Explain which local route a task would take: route --kind KIND [--risk low] [--classification public] [--context N] [--registry FILE] [--budget-bytes N]";

export function run(argv, io, { clock = Date.now } = {}) {
  const { values: v } = parseArgs({ args: argv, options: {
    kind: { type: "string" }, risk: { type: "string", default: "low" }, classification: { type: "string", default: "public" }, context: { type: "string", default: "8192" },
    registry: { type: "string" }, "budget-bytes": { type: "string" }, "author-family": { type: "string" },
  } });
  if (!v.kind) fail("usage", "kind_required");
  const policy = JSON.parse(readFileSync(new URL("./policy.v1.json", import.meta.url), "utf8"));
  const registry = v.registry ? JSON.parse(readFileSync(v.registry, "utf8")) : [];
  const d = createRouter({ policy, registry }).choose({ kind: v.kind, risk: v.risk, classification: v.classification, context_tokens: Number(v.context), author_family: v["author-family"] }, { at: new Date(clock()).toISOString(), budget_bytes: v["budget-bytes"] ? Number(v["budget-bytes"]) : null });
  io.out(pretty(d));
  return d.decision === "route" ? EXIT.ok : EXIT.abstained;
}
