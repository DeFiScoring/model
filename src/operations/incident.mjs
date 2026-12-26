// An incident report from the ledger. It states what was recorded. What it does not know, it lists as open.
import { digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { sanitize } from "../connectors/github/sanitize.mjs";

const iso = (ms) => new Date(ms).toISOString();
const CONFIDENCE = ["unknown", "low", "medium", "high"];
const TEXT = {
  created: () => "Workflow proposed", lease: (b) => `Worker took over with fence ${b.fence}`, intent: (b) => `Announced ${b.kind}, attempt ${b.attempt}`, observed: (b) => `Received ${b.type}`, rollback: () => "Rollback started by a person", looked: (b) => `Last look at ${b.keys.length} unclear operations`,
  outcome: (b) => `Outcome ${b.state}${b.code ? ` (${b.code})` : ""}, known by ${b.via}`, transition: (b) => `${b.from} to ${b.to}${b.facts.reason ? ` because of ${b.facts.reason}` : ""}`,
};

/**
 * cause: { statement, confidence, evidence: [digest] } by whoever investigated, or null.
 * "high" needs a reproduction that ran and showed the failure, and "medium" needs evidence. Otherwise the report lowers it.
 */
export function buildIncident(ledger, wf, { cause = null, reproduction = null, remediation = [], regression_tests = [], actions = [], at }) {
  const v = ledger.view(wf); const events = ledger.events(wf);
  const trouble = events.filter((e) => (e.type === "transition" && ["escalate", "fail_tests", "fail_ci"].includes(e.body.event)) || (e.type === "outcome" && (e.body.ambiguous || e.body.state !== "confirmed")));
  if (!trouble.length) fail("usage", "no_incident_recorded");
  if (cause && !CONFIDENCE.includes(cause.confidence)) fail("usage", "invalid_confidence");
  const reproduced = reproduction?.ran === true && reproduction.failures > 0 && reproduction.failures === reproduction.runs;
  const evidence = cause?.evidence ?? [];
  if (!Array.isArray(evidence)) fail("usage", "invalid_evidence");
  let confidence = cause?.confidence ?? "unknown";
  if (confidence === "high" && !reproduced) confidence = "medium";
  if (["medium", "high"].includes(confidence) && !evidence.length) confidence = "low";
  const unknown = Object.values(v.ops).filter((o) => o.state === "unknown" || o.state === "pending");
  const open = [
    ...actions.filter((a) => !a.done).map((a) => a.what),
    ...(confidence === "high" ? [] : ["Confirm the root cause"]), ...(reproduced ? [] : ["Reproduce the failure in a disposable workspace"]), ...(regression_tests.length ? [] : ["Add a regression test that fails without the fix"]),
    ...unknown.map((o) => `Find out by hand whether ${o.kind} happened`), ...(v.live.length ? [`Decide about ${v.live.length} effects that are still in place`] : []),
  ];
  const symptom = ({ type, body: b }) => {
    if (type === "outcome") return `${v.ops[b.key].kind}: ${b.code ?? b.state}`;
    if (b.event === "fail_ci") return `CI failure of kind ${b.facts.analysis.kind}`;
    return b.event === "escalate" ? `Stopped: ${b.facts.reason}` : "Tests did not pass";
  };
  // What people write into a report can hold a key or an address. The digest covers the cleaned text.
  const clean = (x) => (typeof x === "string" ? sanitize(x, 2000).text : Array.isArray(x) ? x.map(clean) : x && typeof x === "object" ? Object.fromEntries(Object.entries(x).map(([k, y]) => [k, clean(y)])) : x);
  const report = {
    schema: "dsi.incident.v1", workflow: wf, simulation: true, reported_at: iso(at), state: v.state, revision: { repo: v.repo, base: v.base_sha, head: v.head },
    window: { first_symptom: iso(trouble[0].at), last_event: iso(events.at(-1).at) },
    symptoms: [...new Set(trouble.map(symptom))],
    timeline: events.map((e) => ({ seq: e.seq, at: iso(e.at), what: TEXT[e.type](e.body) })),
    analysis: v.analysis ? { kind: v.analysis.kind, confidence: v.analysis.confidence, first_failure: v.analysis.first_failure, alternatives: v.analysis.alternatives, missing_evidence: v.analysis.missing_evidence } : null,
    reproduction: { proposed: v.analysis?.reproduction ?? null, ran: reproduction?.ran === true, runs: reproduction?.runs ?? 0, failures: reproduction?.failures ?? 0 },
    root_cause: { statement: clean(cause?.statement ?? null), confidence, evidence },
    remediation: clean(remediation), regression_tests: clean(regression_tests), effects: { still_in_place: v.live.map(({ kind, target }) => ({ kind, target })), visible_after_rollback: v.residue.map((r) => r.kind), unknown: unknown.map((o) => o.kind) },
    corrective_actions: { done: clean(actions.filter((a) => a.done).map((a) => a.what)), open: clean(open) },
  };
  return { ...report, digest: digest(report) };
}

/** Free text becomes one line in which no link, image, mention or formatting works. */
const cell = (s) => String(s).replace(/[|\n\r]/g, " ").replace(/[<>`]/g, "").replace(/@/g, "(at)").replace(/:\/\//g, ":/ /").replace(/\bwww\./gi, "www ").replace(/[\\*_[\]~!#]/g, "\\$&");
/** For people. */
export function renderIncident(r) {
  const list = (xs) => (xs.length ? xs.map((x) => `- ${cell(typeof x === "string" ? x : JSON.stringify(x))}`).join("\n") : "- None recorded");
  return [
    `# Incident ${cell(r.workflow)}`, `State: ${cell(r.state)}. Simulation only. Digest: ${r.digest}`,
    "## Symptoms", list(r.symptoms), "## Timeline", `| Event | Time | What |\n|---|---|---|\n${r.timeline.map((t) => `| ${t.seq} | ${t.at} | ${cell(t.what)} |`).join("\n")}`,
    "## Reproduction", r.reproduction.ran ? `${r.reproduction.failures} of ${r.reproduction.runs} runs failed.` : "Not run.", ...(r.reproduction.proposed?.argv ? [`Proposed: ${cell(r.reproduction.proposed.argv.join(" "))}`] : []),
    "## Root cause", `${cell(r.root_cause.statement ?? "Not known")}. Confidence: ${r.root_cause.confidence}.`,
    "## Remediation", list(r.remediation), "## Regression tests", list(r.regression_tests),
    "## Effects still in place", list(r.effects.still_in_place.map((e) => `${e.kind} ${e.target}`)), "## Open corrective actions", list(r.corrective_actions.open), "",
  ].join("\n\n");
}
