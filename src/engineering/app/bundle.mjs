// The draft pull request as data: patch, evidence, what a person must do and how to undo it. Nothing is published.
// Each claim names its evidence. claimProblems() looks every claim up again, so a sentence without evidence is found.
import { digest, sha256 } from "../../lib/canonical.mjs";
import { fail } from "../../lib/errors.mjs";
import { code, safe } from "../../planning/text.mjs";
import { family } from "./families.mjs";
import { sealOf } from "./workbench.mjs";

export const BUNDLE = "dsi.engineering-bundle.v1";
/** Only in these states have tests, reviews and CI all passed for the same patch. */
const COMPLETE = Object.freeze(["release_prepared", "decision_pending", "completed_simulation"]);
const label = (s) => s.replaceAll("_", " ").replaceAll("-", " ");

const CLAIMS = {
  reproduced: ({ dossier }) => dossier.reproduction?.stop === null && { text: dossier.reproduction.kind === "test" ? `The failure ${code(dossier.reproduction.target.test)} happened in every run on the base revision.` : `${dossier.reproduction.references.length} references pointed to files that do not exist.`, evidence: digest(dossier.reproduction) },
  verified: ({ view }) => view.receipt?.result === "passed" && view.receipt.subject.digest === view.patch_digest && { text: `${view.receipt.counts.passed} of ${view.receipt.checks.length} checks passed for this patch.`, evidence: digest(view.receipt) },
  reviewed: ({ view }) => view.verdict?.status === "approved" && view.verdict.patch_digest === view.patch_digest && { text: `${view.verdict.accepted.length} separate reviewers approved this patch: ${view.verdict.accepted.map((a) => code(a.by)).join(", ")}.`, evidence: digest(view.verdict.accepted.map((a) => a.digest)) },
  ci_passed: ({ view }) => view.release?.ready === true && view.release.revision.head === view.head && view.release.patch_digest === view.patch_digest && { text: `${view.release.ci.checks.length} required checks passed on this head in the simulation.`, evidence: digest(view.release.ci) },
};
const claims = (parts) => Object.entries(CLAIMS).flatMap(([kind, f]) => { const c = f(parts); return c ? [{ kind, ...c }] : []; });

/** parts: { view, dossier, dossier_digest, patch, events }. The same parts give the same bytes. */
export function buildBundle(parts) {
  const { view: v, dossier, dossier_digest, patch, events, integration, origin = null } = parts, { undo } = dossier.request.inputs ?? {};
  if (v.task.evidence_ids[0] !== `dossier.${dossier_digest}` || digest(dossier) !== dossier_digest) fail("drift", "dossier_of_another_workflow");
  if (patch && sealOf(patch) !== v.patch_digest) fail("drift", "patch_of_another_candidate");
  const own = claims(parts), blockers = [...(patch ? [] : ["no_candidate"]), ...Object.keys(CLAIMS).filter((k) => !own.some((c) => c.kind === k)).map((k) => `not_${k}`), ...(COMPLETE.includes(v.state) ? [] : [`state_${v.state}`])];
  const steps = events.filter((e) => e.type === "transition").map((e) => ({ at: new Date(e.at).toISOString(), event: e.body.event, to: e.body.to, reason: e.body.facts.reason ?? null }));
  const content = {
    schema: BUNDLE, workflow: v.id, draft: true, simulation: true, qualified: false, authorizes: "nothing", authority: integration, state: v.state, stopped_because: v.reason,
    repo: v.repo, base_sha: v.base_sha, issue: v.issue, family: dossier.request.family, title: v.task.title, dossier_digest, specification_digest: dossier.specification?.digest ?? null,
    patch: patch && { digest: v.patch_digest, files: patch.files.map((x) => ({ path: x.path, before_blob: x.before_blob, after_sha256: sha256(x.after), changed_lines: x.changed_lines, diff: x.diff })) },
    origin, claims: own, checks: (v.receipt?.checks ?? []).map(({ id, outcome }) => ({ id, outcome })), rounds: v.candidates.length, history: steps, person: dossier.person, related: dossier.related?.candidates.slice(0, 5) ?? [],
    limitations: [...new Set([...(v.receipt?.limitations ?? []), ...(origin?.generation ? ["A model that is not qualified wrote this patch."] : []), "Tests are the main evidence. Behavior that no test covers can still be wrong.", "GitHub, CI, reviewers and approvals were simulated."])],
    rollback: patch ? [`After a merge: revert the merge commit. That restores ${patch.files.filter((x) => x.before_blob).length} changed files and removes ${patch.files.filter((x) => !x.before_blob).length} new ones.`, ...(undo ?? []), `Before a merge: close the draft and delete its branch. Its head is ${v.head}.`] : [],
    undone: v.state === "rolled_back" ? { left_visible: v.residue.map((r) => r.kind) } : null, blockers,
  };
  return { ...content, ready: blockers.length === 0, bundle_digest: digest(content) };
}

/** Claims that the parts do not support, and a digest that does not fit. An empty list means that each claim has its evidence. */
export function claimProblems(bundle, parts) {
  const { ready, bundle_digest, ...content } = bundle, real = new Map(claims(parts).map((c) => [c.kind, c]));
  return [...bundle.claims.filter((c) => { const r = real.get(c.kind); return !r || r.evidence !== c.evidence || r.text !== c.text; }).map((c) => `unsupported_${c.kind}`), ...(digest(content) === bundle_digest ? [] : ["bundle_digest"]), ...(ready && real.size !== Object.keys(CLAIMS).length ? ["ready_without_evidence"] : [])];
}

/** With the headings of the pull request template. Text from the issue is escaped. */
export function renderBundle(b) {
  const list = (l) => (l.length ? l.map((x) => `- ${x}`) : ["- None."]);
  return ["> Draft from a simulation. It authorizes nothing. A person must review and merge it.", "", "## Issue", "", `Issue ${b.issue}: ${safe(b.title)}`, "", "## Change", "", `${family(b.family).label}. ${b.ready ? "Ready for review." : `**Not ready:** ${b.blockers.map(label).join(", ")}${b.stopped_because ? `. Reason: ${label(b.stopped_because)}` : ""}.`}`, "",
    ...(b.patch ? [...b.patch.files.map((f) => `- ${code(f.path)}: ${f.changed_lines} lines, ${f.before_blob ? "changed" : "new"}`), ""] : []),
    "## Verification", "", `Base revision: ${code(b.base_sha)}`, "", ...list(b.claims.map((c) => `${c.text} Evidence: ${code(c.evidence)}`)), "", ...(b.checks.length ? ["| Check | Result |", "|---|---|", ...b.checks.map((c) => `| ${code(c.id)} | ${c.outcome} |`), ""] : []),
    "## Limitations and rollback", "", ...list(b.limitations.map(safe)), "", "A person must do this:", "", ...list(b.person.map(safe)), "", "To undo it:", "", ...list(b.rollback.map(safe)), ""].join("\n");
}
