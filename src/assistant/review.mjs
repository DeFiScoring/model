// Independent review of the claims that the fixed rules could not settle (#13).
//
// A person can accept a claim, when their decision is authenticated. A model can only object: two models can share the
// same mistake, so its agreement is counted and changes nothing. One objection from anybody withholds the claim.
import { assertContract, utcMillis } from "../contracts/index.mjs";
import { decisionFrom } from "../intake/kit.mjs";
import { digest, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { answerReceipt } from "./ask.mjs";

const subjectOf = (a, c) => digest({ schema: "dsi.claim-review-subject.v1", question: a.question, repo: a.repo, revision: a.revision, release: a.release, text: c.text, quote: c.quote, evidence: c.evidence });

/** What a reviewer gets: the claim, its quote and where to read it. It does not say what the author or another reviewer thought. */
export function reviewPacket(answer) {
  const cited = new Map(answer.evidence.map((e) => [e.id, e.citations]));
  return {
    schema: "dsi.claim-review-packet.v1", question: answer.question, repo: answer.repo, revision: answer.revision, release: answer.release,
    items: answer.claims.filter((c) => c.support === "needs_review").map((c) => ({ subject: subjectOf(answer, c), claim: c.text, quote: c.quote, citations: c.evidence.flatMap((id) => cited.get(id) ?? []), look_for: c.questions, ask: "Do the cited lines, read in full, say this? Answer allow, deny or abstain." })),
  };
}

/**
 * decisions: Decision v1 objects of kind "review". With authenticate: { subject, envelope }, where subject is the one of the
 * packet item that was reviewed. authenticate(envelope, { purpose, subject, at }) returns the decision or throws.
 * author_ids: the actors that wrote the answer. They cannot review it under any name.
 * identity_of(name): who is behind a name, or null when it is not registered, as identityOf() of src/authority. It is
 * required with authenticate, because two names can belong to one person.
 */
export function applyReviews(answer, decisions, { authenticate = null, identity_of = null, author_ids = ["model.local"], at, query, ctx }) {
  if (authenticate !== null && typeof identity_of !== "function") fail("usage", "identities_required");
  // Without signatures a name proves nothing, and a claim cannot become "reviewed". Then only the spelling is compared.
  const who = identity_of ?? ((name) => name.normalize("NFKC").trim().toLowerCase()), authors = author_ids.map(who);
  const now = utcMillis(at), refused = [], by = new Map();
  const claims = new Map(answer.claims.filter((c) => c.support === "needs_review").map((c) => [subjectOf(answer, c), c]));
  for (const [n, given] of decisions.entries()) {
    const subject = authenticate === null ? null : given?.subject, envelope = authenticate === null ? given : given?.envelope;
    if (authenticate !== null && !claims.has(subject)) { refused.push({ n, reason: "other_subject" }); continue; }
    let d;
    try { d = assertContract("decision", decisionFrom(authenticate, envelope, { purpose: "claim-review", subject, at })); } catch { refused.push({ n, reason: "decision_not_valid" }); continue; }
    const why = d.kind !== "review" ? "not_a_review" : !claims.has(d.subject.digest) || (subject !== null && d.subject.digest !== subject) ? "other_subject"
      : authors.includes(null) ? "author_unknown" : who(d.decided_by.id) === null ? "reviewer_unknown" : authors.includes(who(d.decided_by.id)) ? "reviewer_is_author"
      : !(utcMillis(d.decided_at) <= now && now < utcMillis(d.expires_at)) ? "outside_its_time" : null;
    if (why) { refused.push({ n, reason: why }); continue; }
    const r = by.get(d.subject.digest) ?? by.set(d.subject.digest, new Map()).get(d.subject.digest), id = who(d.decided_by.id), had = r.get(id);
    // A reviewer who said both things has not decided. The objection stands.
    if (!had || d.outcome === "deny") r.set(id, d);
  }
  const kept = [], rejected = [...answer.rejected_claims];
  for (const c of answer.claims) {
    const said = [...(by.get(subjectOf(answer, c))?.values() ?? [])];
    if (!said.length) { kept.push(c); continue; }
    if (said.some((d) => d.outcome === "deny")) { rejected.push({ claim_digest: sha256(c.text), reason: "reviewer_objected" }); continue; }
    const people = said.filter((d) => d.outcome === "allow" && d.decided_by.kind === "human");
    const review = { accepted_by_people: people.length, accepted_by_models: said.filter((d) => d.outcome === "allow" && d.decided_by.kind === "model").length, authenticated: authenticate !== null, decisions: said.map((d) => digest(d)).sort() };
    kept.push({ ...c, support: people.length && authenticate ? "reviewed" : "needs_review", review });
  }
  const { receipt, ...old } = answer, abstained = !kept.length && !old.facts.length;
  const body = { ...old, status: abstained ? "abstained" : old.status, abstention_reason: abstained ? old.abstention_reason ?? "no_claim_was_supported" : old.abstention_reason, answered_by: abstained ? null : old.answered_by, claims: kept, claims_to_review: kept.filter((c) => c.support === "needs_review").length, rejected_claims: rejected, refused_reviews: refused };
  return { ...body, receipt: answerReceipt(body, { query, input_digests: receipt.input_digests, ctx, role: receipt.author.role }) };
}
