// Places where two areas exist and do not meet yet. Each probe reads the combined tree as text or JSON. A probe whose
// files are absent is "unknown", so an area that is missing never looks connected.
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

/** `needs` lists the files a probe reads. `connected` gets their text in that order. */
const JOINTS = [
  {
    id: "research-class", issues: [12, 13], needs: ["src/retrieval/retriever.mjs", "src/assistant/retrieval.mjs"], what: "Released research reaches the assistant as restricted, because its access class is lost on the way. The shipped policy then refuses every answer from research.",
    connected: (r, a) => r.includes("access_class") && a.includes("access_class"),
  },
  { id: "ask-release", issues: [13, 12], needs: ["src/assistant/command.mjs"], what: "`dsi ask` accepts only `--release none`. The retrieval adapter is reachable from code, not from the command.", connected: (s) => !s.includes("release_store_not_connected") },
  { id: "ask-broker", issues: [13, 3], needs: ["src/assistant/backend.mjs"], what: "`dsi ask` uses its own fixed policy for public text and no session of the capability broker.", connected: (s) => s.includes("sessionBroker") },
  {
    id: "service-roles", issues: [2, 3, 18], needs: ["policy/capabilities/policy.v1.json", "policy/capabilities/broker.mjs", "contracts/schemas/common.v1.schema.json"], what: "The service roles exist in the contract. The broker still signs as a reviewer, and drafts are submitted by a writing role.",
    connected: (p, b, c) => { const s = JSON.parse(c).$defs.service_role?.enum ?? []; return s.length > 0 && s.every((r) => p.includes(`"${r}"`) || b.includes(`'${r}'`) || b.includes(`"${r}"`)); },
  },
  { id: "repair-signed-reviews", issues: [17, 16], needs: ["src/engineering/repair.mjs"], what: "`repair` records unsigned reviews, so it cannot run against a task store that checks signatures.", connected: (s) => /\bsign\(/.test(s) },
  { id: "calculation-replay", issues: [25, 24], needs: ["src/validation/replay.mjs"], what: "Research results without a score have no replay in the validation area. A proposal is in this directory.", connected: (s) => s.includes("dsi.calculation-replay") },
  { id: "live-draft-submission", issues: [18, 3], needs: ["policy/capabilities/policy.v1.json"], what: "Drafts go to an in-memory GitHub only. The real destination is switched off on purpose until its owner accepts it.", off: "disabled", connected: (p) => JSON.parse(p).destinations["github-draft-pr"]?.enabled === true },
];

/** Source without its comments: a note about a connection is not a connection. A URL keeps its slashes. */
const code = (text) => text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1");
const read = (file) => (file.endsWith(".mjs") ? code(readFileSync(file, "utf8")) : readFileSync(file, "utf8"));

export function joints(dir) {
  return JOINTS.map(({ id, issues, needs, what, connected, off = "open" }) => {
    const files = needs.map((p) => path.join(dir, p));
    const state = !files.every((f) => existsSync(f)) ? "unknown" : connected(...files.map(read)) ? "connected" : off;
    return { id, issues, state, what };
  });
}
