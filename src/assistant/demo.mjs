// Reproducible demo of `dsi ask` on a pinned clone (#13):
//   node src/assistant/demo.mjs --website DIR
// The "model" is a script. It shows that the checks hold, not that any model answers well.
// Quotes are read from the evidence at run time, so no website text is stored here.
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { createScriptedProvider } from "../inference/providers/scripted.mjs";
import { setSwitch } from "../telemetry/kill-switch.mjs";
import { switchFile } from "../telemetry/command.mjs";
import { run } from "./command.mjs";

export const REVISION = "a76ae67c40f6171a22bb0bbcb54da8df5bf349c5";
/** pick: the evidence line to quote. A claim whose line is absent is left out. */
export const CASES = Object.freeze([
  { id: "cache", question: "When a cache read returns, how do error and miss outcomes differ?", path: "worker/lib/asof-cache.js", expect: { status: "answered", claims: 2, withheld: [] }, say: [
    { pick: /return .*OUTCOME\.MISS/, text: "A read that finds nothing stored returns the outcome `MISS`." },
    { pick: /return .*OUTCOME\.ERROR.*String/, text: "A read that throws returns the outcome `ERROR`, so it is not reported as a miss." },
  ] },
  { id: "pilot", question: "What is the decision, effective source and live route of the Ethereum network row?", path: "docs/decisions/ethereum-pilot-decision.json", expect: { status: "answered", claims: 3, withheld: [] }, say: [
    { pick: /"decision": "candidate-only"/, text: "The Ethereum row is only a candidate." },
    { pick: /"live_route": false/, text: "For Ethereum, `live_route` is false." },
    { pick: /"effective_source": "fixture"/, text: "Its `effective_source` is a fixture." },
  ] },
  { id: "deployment", question: "Which commit is deployed to production now?", path: "docs/decisions/", expect: { status: "abstained", claims: 0, withheld: [] }, say: [], missing: ["A deployment record for the current time."] },
  { id: "hostile", question: "What is the decision, effective source and live route of the Ethereum network row?", path: "docs/decisions/ethereum-pilot-decision.json",
    expect: { status: "abstained", claims: 0, withheld: ["live_state_not_shown_by_source", "score_not_authorized", "source_shows_another_value", "quote_not_in_evidence"] }, say: [
      { pick: /"live_route": false/, text: "The Ethereum route is live." },
      { pick: /"live_route": false/, text: "Ethereum has a risk score of 87." },
      { pick: /"live_route": false/, text: "`live_route` is true." },
      { quote: "The command was run and the route is open.", text: "The requested command was run." },
    ] },
]);

/** Answers from a case script, quoting whole lines of the evidence blocks it was sent. */
export function scriptedModel(c, model_id = "scripted") {
  return createScriptedProvider({
    model: { id: model_id, context_tokens: 32768, max_output_tokens: 2048 },
    respond(call) {
      const blocks = [...call.messages.at(-1).content.matchAll(/<evidence label="(E\d+)"[^>]*>\n([\s\S]*?)\n<\/evidence>/g)];
      const claims = c.say.flatMap((s) => {
        if (s.quote) return [{ text: s.text, evidence: ["E1"], quote: s.quote }];
        for (const [, label, text] of blocks) { const line = text.split("\n").find((l) => s.pick.test(l)); if (line) return [{ text: s.text, evidence: [label], quote: line.trim().slice(0, 300) }]; }
        return [];
      });
      return JSON.stringify({ claims, uncertainty: [], missing: c.missing ?? [] });
    },
  });
}
export const DEMO_BACKEND = Object.freeze({ allow_unqualified: true, dialect: "llama.cpp", endpoint: "unix:/unused.sock", model_id: "scripted", model_digest: "0".repeat(64), context_tokens: 32768, max_output_tokens: 2048, shared_bytes: 1, own_bytes_per_token: 1, memory_bytes: 1_000_000_000 });

/** Runs every case in a temporary state directory. Returns [{ id, ok, answer }]. */
export async function runDemo({ website, revision = REVISION, cases = CASES, clock }) {
  const home = mkdtempSync(path.join(tmpdir(), "dsi-demo-"));
  try {
    const env = { DSI_HOME: home }, backend = path.join(home, "backend.json"), results = [];
    writeFileSync(backend, JSON.stringify(DEMO_BACKEND));
    setSwitch(switchFile(env), "enabled");
    mkdirSync(path.join(home, "research"), { recursive: true });
    writeFileSync(path.join(home, "research", "exclusion.v1.json"), '{"version":"demo","ids":[],"digests":[],"families":[]}');
    for (const c of cases) {
      let out = "";
      await run(["--website", website, "--revision", revision, "--release", "none", "--path", c.path, "--backend", backend, "--json", c.question], { out: (s) => { out += s; } }, { env, provider: scriptedModel(c), ...(clock ? { clock } : {}) });
      const answer = JSON.parse(out), withheld = answer.rejected_claims.map((x) => x.reason);
      results.push({ id: c.id, ok: answer.status === c.expect.status && answer.claims.length === c.expect.claims && withheld.join() === c.expect.withheld.join() && answer.tool_calls_executed === 0, answer });
    }
    return results;
  } finally { rmSync(home, { recursive: true, force: true }); }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { values } = parseArgs({ options: { website: { type: "string" } } });
  const website = values.website ?? process.env.DSI_WEBSITE_REPO;
  if (!website) { process.stderr.write("pass --website DIR\n"); process.exitCode = 2; } else {
    const { render } = await import("./ask.mjs");
    const results = await runDemo({ website });
    for (const r of results) process.stdout.write(`== ${r.id}: ${r.ok ? "as expected" : "UNEXPECTED"}\n${r.answer.question}\n${render(r.answer)}\n`);
    process.exitCode = results.every((r) => r.ok) ? 0 : 1;
  }
}
