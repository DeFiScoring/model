// The draft pull request as data: patch, evidence, what a person must do and how to undo it. Nothing is published.
// Each claim names its evidence. claimProblems() looks every claim up again, so a sentence without evidence is found.
import { digest, sha256 } from "../../lib/canonical.mjs";
import { plain, same } from "../../operations/reviews.mjs";
import { fail } from "../../lib/errors.mjs";
import { code, safe } from "../../planning/text.mjs";
import { family } from "./families.mjs";
import { WHOLE } from "../patch.mjs";
import { QUESTION, sealOf } from "./workbench.mjs";

export const BUNDLE = "dsi.engineering-bundle.v1";
/** Only in these states have tests, reviews and CI all passed for the same patch. */
const COMPLETE = Object.freeze(["release_prepared", "decision_pending", "completed_simulation"]);
const label = (s) => s.replaceAll("_", " ").replaceAll("-", " ");

const candidateOf = (v) => ({ kind: "patch", digest: v.patch_digest, base_sha: v.base_sha, head: v.head });
/**
 * strength: `observed` ran here and can run again, `reviewed` is the judgement of somebody else, `simulated` is a stand-in and proves only
 * that the process works. `recheck` says how a reader finds out alone.
 */
const CLAIMS = {
  reproduced: ({ dossier }) => dossier.reproduction?.stop === null && {
    text: dossier.reproduction.kind === "test" ? `The failure ${code(dossier.reproduction.target.test)} happened in every run on the base revision.` : `${dossier.reproduction.references.length} references pointed to files that do not exist.`,
    subject: { kind: "revision", digest: dossier.base_sha }, strength: "observed", evidence: { type: "reproduction", digest: digest(dossier.reproduction), checks: [] }, recheck: dossier.reproduction.kind === "test" ? `Run ${dossier.reproduction.test_file} on the base revision with the test of the request.` : "Look up each reference on the base revision.",
  },
  verified: ({ view: v }) => v.receipt?.result === "passed" && v.receipt.subject.digest === v.patch_digest && {
    text: `${v.receipt.counts.passed} of ${v.receipt.checks.length} checks passed for this patch.`,
    subject: candidateOf(v), strength: "observed", evidence: { type: "receipt", id: v.receipt.id, digest: digest(v.receipt), by: v.receipt.verifier.id, checks: v.receipt.checks.filter((c) => c.outcome === "passed").map((c) => c.id) }, recheck: "Apply the patch to the base revision and run the same test files.",
  },
  reviewed: ({ view: v, integration }) => v.verdict?.status === "approved" && v.verdict.patch_digest === v.patch_digest && v.verdict.head === v.head && {
    text: `${v.verdict.accepted.length} separate reviewers approved this patch: ${v.verdict.accepted.map((a) => code(a.by)).join(", ")}.`,
    subject: candidateOf(v), strength: "simulated", evidence: { type: "decisions", digest: digest(v.verdict.accepted.map((a) => a.digest)), authority: integration ?? null, decisions: v.verdict.accepted.map(({ by, role, digest: d, expires_at }) => ({ by, role, digest: d, expires_at })), checks: [] }, recheck: "Check the signature, the subject and the end date of each decision.",
  },
  ci_passed: ({ view: v }) => v.release?.ready === true && v.release.revision.head === v.head && v.release.patch_digest === v.patch_digest && {
    text: `${v.release.ci.checks.length} required checks passed on this head in the simulation.`,
    subject: candidateOf(v), strength: "simulated", evidence: { type: "ci", digest: digest(v.release.ci), checks: v.release.ci.checks.map((c) => c.name ?? String(c)) }, recheck: "Run the required checks on the head in the real repository.",
  },
};
const claims = (parts) => Object.entries(CLAIMS).flatMap(([kind, f]) => { const c = f(parts); return c ? [{ kind, ...c }] : []; });
/** What a person signed, and for what. The ledger checked each one against the exact release or question before it counted. */
const approvals = (v, events) => events.flatMap((e) => { const a = e.body?.facts?.approval ?? e.body?.approval; return a ? [{ step: e.body.event ?? e.type, outcome: a.outcome, by: a.by, digest: a.digest, simulated: true, at: new Date(e.at).toISOString(), release_digest: v.release?.release_digest ?? null, patch_digest: v.patch_digest, head: v.head }] : []; });
const asked = (v) => (v.receipt?.limitations ?? []).filter((l) => l.startsWith(QUESTION)).map((l) => l.slice(QUESTION.length));
/** A patch whose receipt does not ask for the whole change was not made by this application, or somebody took the question out. */
const neverAsked = (v) => v.receipt !== null && v.receipt !== undefined && !asked(v).some((t) => t.startsWith(WHOLE));
/** The name of a question: its text and the exact patch. An answer for another patch answers nothing. */
export const questionId = (view, text) => digest({ patch: view.patch_digest, text });
/** What a reviewer signs to answer a question. It holds the question, which names the patch, and the reason. */
export const answerSubject = ({ question, meant, why }) => digest({ schema: "dsi.question-answer.v1", question, meant, why });
/**
 * Questions that no accepted reviewer has answered. An approval alone is no answer, because it does not say that the question was read.
 * @param answers [{ question: questionId(), meant: true, why, envelope }]
 * The question about the whole change needs a person: { id, person, kind: "human" } from the signer, and neither the author nor another account of the author. A model that approves
 * the patch cannot answer it.
 * @param signer (envelope, answerSubject()) → { id, person, kind } of the account that signed exactly this, or null. The host takes the
 *   person and the kind from its registry, never from the envelope alone. Without a signer no answer counts
 */
export function openQuestions(view, answers = [], signer = null) {
  const people = new Set((view.verdict?.accepted ?? []).map((a) => a.by));
  const mayAnswer = (text, by) => (text.startsWith(WHOLE) ? by?.kind === "human" && !!view.author?.id && !!view.author_person && named(by.id) && named(by.person) && !same(by.id, view.author.id) && !same(by.person, view.author_person) : people.has(by?.id ?? null));
  const counts = (a, text) => a?.question === questionId(view, text) && a.meant === true && typeof a.why === "string" && a.why.trim().length > 0 && mayAnswer(text, signer?.(a.envelope, answerSubject(a)) ?? null);
  return asked(view).filter((text) => !answers.some((a) => counts(a, text)));
}
const named = (x) => typeof x === "string" && plain(x) !== "";
const signedBy = (by) => ({ by: by?.id ?? null, kind: by?.kind ?? null });
/** What nobody knows. A reader must not take silence for a result. */
const unknowns = ({ view: v, dossier }) => [
  ...asked(v).map((text) => ({ kind: "question", id: questionId(v, text), text })),
  ...(dossier.evidence?.known === false ? [{ kind: "no_sources", text: `No approved source was found for this work: ${label(dossier.evidence.reason)}.` }] : []),
  ...(dossier.experience?.known === false ? [{ kind: "no_experience", text: `Earlier work on these files is not known: ${label(dossier.experience.reason)}.` }] : []),
];

/** parts: { view, dossier, dossier_digest, patch, events }. The same parts give the same bytes. */
export function buildBundle(parts) {
  const { view: v, dossier, dossier_digest, patch, events, integration, origin = null, answers = [], signer = null } = parts, { undo } = dossier.request.inputs ?? {};
  if (v.task.evidence_ids[0] !== `dossier.${dossier_digest}` || digest(dossier) !== dossier_digest) fail("drift", "dossier_of_another_workflow");
  if (patch && sealOf(patch) !== v.patch_digest) fail("drift", "patch_of_another_candidate");
  const own = claims(parts), blockers = [...(patch ? [] : ["no_candidate"]), ...Object.keys(CLAIMS).filter((k) => !own.some((c) => c.kind === k)).map((k) => `not_${k}`), ...(COMPLETE.includes(v.state) ? [] : [`state_${v.state}`]), ...(openQuestions(v, answers, signer).length ? ["questions_not_answered"] : []), ...(neverAsked(v) ? ["whole_change_not_asked"] : [])];
  const steps = events.filter((e) => e.type === "transition").map((e) => ({ at: new Date(e.at).toISOString(), event: e.body.event, to: e.body.to, reason: e.body.facts.reason ?? null }));
  const content = {
    schema: BUNDLE, workflow: v.id, draft: true, simulation: true, qualified: false, authorizes: "nothing", authority: integration, state: v.state, stopped_because: v.reason,
    repo: v.repo, base_sha: v.base_sha, issue: v.issue, family: dossier.request.family, title: v.task.title, dossier_digest, specification_digest: dossier.specification?.digest ?? null,
    patch: patch && { digest: v.patch_digest, files: patch.files.map((x) => ({ path: x.path, before_blob: x.before_blob, after_sha256: sha256(x.after), changed_lines: x.changed_lines, diff: x.diff })) },
    origin, claims: own, approvals: approvals(v, events), unknown: unknowns(parts), answers: answers.map((a) => ({ question: a.question, ...signedBy(signer?.(a.envelope, answerSubject(a))), meant: a.meant, why: a.why, envelope_digest: digest(a.envelope ?? null) })), checks: (v.receipt?.checks ?? []).map(({ id, outcome }) => ({ id, outcome })), rounds: v.candidates.length, history: steps, person: dossier.person, related: dossier.related?.candidates.slice(0, 5) ?? [],
    limitations: [...new Set([...(v.receipt?.limitations ?? []).filter((l) => !l.startsWith(QUESTION)), ...(origin?.generation ? ["A model that is not qualified wrote this patch."] : []), "Tests are the main evidence. Behavior that no test covers can still be wrong.", "GitHub, CI, reviewers and approvals were simulated."])],
    rollback: patch ? [`After a merge: revert the merge commit. That restores ${patch.files.filter((x) => x.before_blob).length} changed files and removes ${patch.files.filter((x) => !x.before_blob).length} new ones.`, ...(undo ?? []), `Before a merge: close the draft and delete its branch. Its head is ${v.head}.`] : [],
    undone: v.state === "rolled_back" ? { left_visible: v.residue.map((r) => r.kind) } : null, blockers,
  };
  return { ...content, ready: blockers.length === 0, bundle_digest: digest(content) };
}

/** Claims that the parts do not support, and a digest that does not fit. An empty list means that each claim has its evidence. */
export function claimProblems(bundle, parts) {
  const { ready, bundle_digest, ...content } = bundle, real = new Map(claims(parts).map((c) => [c.kind, c]));
  return [...bundle.claims.filter((c) => { const r = real.get(c.kind); return !r || digest(r) !== digest(c); }).map((c) => `unsupported_${c.kind}`), ...(digest(content) === bundle_digest ? [] : ["bundle_digest"]), ...(ready && real.size !== Object.keys(CLAIMS).length ? ["ready_without_evidence"] : []), ...(ready && openQuestions(parts.view, parts.answers, parts.signer).length ? ["ready_with_open_questions"] : []), ...(ready && neverAsked(parts.view) ? ["ready_without_the_whole_change"] : [])];
}

/** With the headings of the pull request template. Text from the issue is escaped. */
export function renderBundle(b) {
  const list = (l) => (l.length ? l.map((x) => `- ${x}`) : ["- None."]);
  return ["> Draft from a simulation. It authorizes nothing. A person must review and merge it.", "", "## Issue", "", `Issue ${b.issue}: ${safe(b.title)}`, "", "## Change", "", `${family(b.family).label}. ${b.ready ? "Ready for review." : `**Not ready:** ${b.blockers.map(label).join(", ")}${b.stopped_because ? `. Reason: ${label(b.stopped_because)}` : ""}.`}`, "",
    ...(b.patch ? [...b.patch.files.map((f) => `- ${code(f.path)}: ${f.changed_lines} lines, ${f.before_blob ? "changed" : "new"}`), ""] : []),
    "## Verification", "", `Base revision: ${code(b.base_sha)}`, "", ...list(b.claims.map((c) => `${c.text} (${c.strength}) Evidence: ${c.evidence.type} ${code(c.evidence.digest)}`)), "", ...(b.unknown.length ? ["Not known, or a question for you:", "", ...list(b.unknown.map((u) => safe(u.text))), ""] : []), ...(b.checks.length ? ["| Check | Result |", "|---|---|", ...b.checks.map((c) => `| ${code(c.id)} | ${c.outcome} |`), ""] : []),
    ...(b.answers.length ? ["Answers:", "", ...list(b.answers.map((a) => `${b.unknown.find((u) => u.id === a.question)?.text.startsWith(WHOLE) ? "The whole change" : `Question ${a.question.slice(0, 12)}`}: ${a.by === null ? "no valid signature" : `${code(a.by)} (${a.kind === "human" ? "person" : a.kind})`}`)), ""] : []),
    "## Limitations and rollback", "", ...list(b.limitations.map(safe)), "", "A person must do this:", "", ...list(b.person.map(safe)), "", "To undo it:", "", ...list(b.rollback.map(safe)), ""].join("\n");
}
