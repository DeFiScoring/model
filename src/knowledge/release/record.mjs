// Admission: one candidate passage + a use grant + a human decision -> one knowledge record.
//
// The record has the wire shape of intel.knowledge-record v1. The document citation travels inside `data`,
// so a document keeps its own locator and never gets an invented Git path, commit or line.
import { assertContract, decisionAllows } from "../../contracts/index.mjs";
import { canonical, decisionFrom, digest, DIGEST, fail, hasExactly, isObj, isUtc, sameIdentity, secretKind, sha256, SOURCE_KEY, utcMs } from "../../intake/kit.mjs";
import { excluded } from "./exclusion.mjs";

/** embedding is a separate right: permission to quote a passage does not permit a vector of it. */
export const USES = Object.freeze(["storage", "indexing", "rag", "embedding", "training", "redistribution"]);
export const CONFIDENCE = Object.freeze(["high", "medium", "low", "unrated"]);
export const RECORD_ID = /^[a-z][a-z0-9_.:-]{2,127}$/;
/** test() reads null as "null" and ["x"] as "x". A value that is not a string has to fail. */
export const matches = (pattern, x) => typeof x === "string" && pattern.test(x);
const TOKEN = /^[a-z][a-z0-9_-]{0,63}$/;
const RECORD_FIELDS = ["class", "data", "depends_on", "evidence", "kind", "provenance", "record_id", "schema", "title", "version"];
const DATA_FIELDS = ["access_class", "citation", "claim", "confidence", "decision_checked", "decision_digest", "family", "grant", "injection_suspect", "lineage", "original_ids", "passage_digest", "review_expires_at", "source_state", "stance", "supersedes", "text", "valid_from"];
const ACCESS = ["programme-internal", "restricted", "public"];
const STATES = ["proposed", "verified", "rejected", "superseded", "unclassified"];

export function checkGrant(g) {
  if (!hasExactly(g, ["schema", "grant_id", "source_id", "licence", "rights", "purposes", "audience", "granted_by", "reviewer", "issued_at", "expires_at"]) || g.schema !== "dsi.grant.v1") fail("grant_malformed", "fields");
  if (!matches(TOKEN, g.grant_id) || !matches(SOURCE_KEY, g.source_id)) fail("grant_malformed", "ids");
  if (typeof g.licence !== "string" || !g.licence.trim() || /^(unknown|none|n\/a|unlicensed|tbd)$/i.test(g.licence.trim())) fail("licence_missing");
  if (!hasExactly(g.rights, USES) || Object.values(g.rights).some((v) => typeof v !== "boolean")) fail("grant_malformed", "rights");
  if (g.rights.rag && !(g.rights.storage && g.rights.indexing)) fail("grant_malformed", "rag needs storage and indexing");
  if (g.rights.embedding && !g.rights.indexing) fail("grant_malformed", "embedding needs indexing");
  for (const list of [g.purposes, g.audience]) if (!Array.isArray(list) || !list.length || list.length > 16 || list.some((x) => !matches(TOKEN, x))) fail("grant_malformed", "purpose or audience");
  if (typeof g.granted_by !== "string" || !g.granted_by.trim() || typeof g.reviewer !== "string" || !g.reviewer.trim()) fail("grant_malformed", "people");
  if (sameIdentity(g.granted_by, g.reviewer)) fail("self_review", "the grant");
  if (!(utcMs(g.issued_at) < utcMs(g.expires_at))) fail("grant_malformed", "dates");
  return g;
}

/** Whether a grant permits this exact use now. Anything unstated is a denial. at is in ms. */
export function grantAllows(g, { use, purpose, audience, at }) {
  if (!USES.includes(use) || g.rights[use] !== true) return "right_not_granted";
  if (!g.purposes.includes(purpose)) return "purpose_not_granted";
  if (!g.audience.includes(audience)) return "audience_not_granted";
  return at >= utcMs(g.issued_at) && at < utcMs(g.expires_at) ? null : "grant_expired";
}

const FRAMING = ["kind", "title", "depends_on", "confidence", "valid_from", "review_expires_at", "supersedes", "claim", "stance"];
/** One form for one framing, so that the subject can be computed again from the record. A field that no record holds is refused. */
function framed(f) {
  if (!isObj(f) || Object.keys(f).some((k) => !FRAMING.includes(k)) || !Array.isArray(f.depends_on)) fail("framing_malformed");
  return { kind: f.kind, title: f.title, depends_on: [...f.depends_on].sort(), confidence: f.confidence, valid_from: f.valid_from, review_expires_at: f.review_expires_at, supersedes: f.supersedes ?? [], claim: f.claim ?? "", stance: f.stance ?? "" };
}
/** What the reviewer approves. Any change to the passage, its citation, the grant or the framing needs a new decision. */
export const admissionSubject = ({ candidate, grant, framing }) => ({ schema: "dsi.admission-subject.v2", candidate_id: candidate.candidate_id, citation: candidate.citation, passage_digest: candidate.passage_digest, source_state: candidate.source_state, access_class: candidate.access_class, lineage: candidate.lineage, family: candidate.family ?? "", original_ids: candidate.original_ids ?? [], injection_suspect: candidate.injection_suspect === true, grant: digest(grant), framing: framed(framing) });
/** The first characters of a text, without half of a character at the end. */
const head = (s, n) => s.slice(0, n).replace(/[\ud800-\udbff]$/, "");
const evidenceOf = (citation, text) => [{ digest: `sha256:${citation.text_digest ?? citation.span_sha256}`, quote: head(text, 200) }];

/**
 * framing: { kind, title, depends_on, confidence, valid_from, review_expires_at, supersedes, claim?, stance? }.
 * decision_id is the position of the decision in the private admission log. resolve(citation) returns the cited
 * text from the source store, and current(candidate) returns the candidate as the store has it now. Both come from
 * the intake module: resolveCitation() and currentCandidate().
 * authenticate: see decisionFrom(). Without it nothing is admitted, except with simulated: true, which is for tests. The release signature does not replace it, because it signs what is already admitted.
 * The record says in decision_checked whether it was there. That is a note for the reader and no proof: gate.mjs asks the ledger.
 * principal(name) returns the registered ID of a person, or null. Without it, the self-review check compares spellings.
 */
export function admit({ candidate: c, grant, framing, decision, decision_id, exclusion, resolve, current, authenticate = null, simulated = false, principal = null, at }) {
  checkGrant(grant);
  const who = (name) => (principal === null ? name : principal(name) ?? fail("person_not_registered"));
  if (excluded(exclusion, c)) fail("evaluation_material");
  if (c.access_class === "withheld") fail("access_class_withheld");
  if (sha256(c.text) !== c.passage_digest) fail("passage_digest_mismatch");
  if (secretKind(c.text)) fail("secret_like_value");
  assertContract("citation", c.citation);
  // A candidate can be corrected or withheld after it was listed. Its labels also have to be the store's own.
  if (digest(current(c)) !== digest(c)) fail("candidate_not_current");
  // The citation must lead back to exactly this text. This catches a swapped object, text or passage digest.
  if (resolve(c.citation) !== c.text) fail("citation_does_not_resolve");
  if (![c.citation.source_id, c.parent_source_id].includes(grant.source_id)) fail("grant_for_other_source");
  if (!grant.rights.storage || !(utcMs(at) >= utcMs(grant.issued_at) && utcMs(at) < utcMs(grant.expires_at))) fail("grant_not_in_force");
  if (authenticate === null && simulated !== true) fail("authentication_required");
  const subject = admissionSubject({ candidate: c, grant, framing });
  decision = decisionFrom(authenticate, decision, { purpose: "knowledge_admit", subject, at });
  const v = decisionAllows(decision, { kind: "human-approval", subjectKind: "evidence", subject, at });
  if (!v.ok) fail("not_admitted", v.reason);
  if ([c.exported_by, grant.granted_by].some((name) => sameIdentity(who(decision.decided_by.id), who(name)))) fail("self_review", "the admission");
  // Who exported a source cannot be the one who checked its rights.
  if (sameIdentity(who(grant.reviewer), who(c.exported_by))) fail("self_review", "the rights review");
  const record = {
    schema: "intel.knowledge-record", version: 1, class: "admitted-knowledge", kind: framing.kind, title: framing.title,
    record_id: recordId(c), depends_on: [...framing.depends_on].sort(), evidence: evidenceOf(c.citation, c.text),
    provenance: { candidate_id: c.candidate_id, decision_id },
    data: {
      text: c.text, passage_digest: c.passage_digest, citation: canonical(c.citation), grant: canonical(grant), decision_digest: digest(decision), decision_checked: authenticate !== null, source_state: c.source_state, access_class: c.access_class, lineage: canonical(c.lineage),
      original_ids: canonical(c.original_ids ?? []), family: c.family ?? "", claim: framing.claim ?? "", stance: framing.stance ?? "", confidence: framing.confidence, valid_from: framing.valid_from, review_expires_at: framing.review_expires_at, supersedes: canonical(framing.supersedes ?? []), injection_suspect: c.injection_suspect === true,
    },
  };
  return checkRecord(record);
}
/** One cited passage has one ID, in every generation. */
export const recordId = (c) => `doc.${digest({ citation: c.citation, passage: c.passage_digest }).slice(0, 40)}`;

/**
 * The subject that the reviewer of this record must have approved. The release gate asks the authority for it. Fields
 * that follow from others are calculated again here, because the reviewer did not sign them separately.
 */
export function subjectOfRecord(r) {
  const { data: d } = checkRecord(r), citation = JSON.parse(d.citation);
  if (r.record_id !== recordId({ citation, passage_digest: d.passage_digest }) || digest(r.evidence) !== digest(evidenceOf(citation, d.text))) fail("record_malformed", "derived fields");
  return admissionSubject({
    candidate: { candidate_id: r.provenance.candidate_id, citation, passage_digest: d.passage_digest, source_state: d.source_state, access_class: d.access_class, lineage: JSON.parse(d.lineage), family: d.family, original_ids: JSON.parse(d.original_ids), injection_suspect: d.injection_suspect }, grant: JSON.parse(d.grant),
    framing: { kind: r.kind, title: r.title, depends_on: r.depends_on, confidence: d.confidence, valid_from: d.valid_from, review_expires_at: d.review_expires_at, supersedes: JSON.parse(d.supersedes), claim: d.claim, stance: d.stance },
  });
}

const json = (s) => { try { const v = JSON.parse(s); return canonical(v) === s ? v : undefined; } catch { return undefined; } };
/** Complete shape check of a record, whether it was built here or read from a signed release. */
export function checkRecord(r) {
  const bad = (what) => fail("record_malformed", what);
  if (!hasExactly(r, RECORD_FIELDS) || r.schema !== "intel.knowledge-record" || r.version !== 1 || r.class !== "admitted-knowledge") bad("fields");
  if (!matches(RECORD_ID, r.record_id) || !matches(/^[a-z][a-z0-9-]{0,63}$/, r.kind) || typeof r.title !== "string" || !r.title || r.title.length > 200) bad("identity");
  if (!Array.isArray(r.depends_on) || r.depends_on.length > 64 || r.depends_on.some((d) => !matches(RECORD_ID, d) || d === r.record_id)) bad("depends_on");
  if (!Array.isArray(r.evidence) || r.evidence.length > 32 || r.evidence.some((e) => !hasExactly(e, ["digest", "quote"]) || !matches(/^sha256:[0-9a-f]{64}$/, e.digest) || typeof e.quote !== "string" || e.quote.length > 2000)) bad("evidence");
  if (!hasExactly(r.provenance, ["candidate_id", "decision_id"]) || !matches(/^cnd_[A-Za-z0-9_-]{4,60}$/, r.provenance.candidate_id) || !Number.isSafeInteger(r.provenance.decision_id) || r.provenance.decision_id < 1) bad("provenance");
  const d = r.data;
  if (!hasExactly(d, DATA_FIELDS) || Object.values(d).some((v) => typeof v === "string" && v.length > 4000)) bad("data");
  if (typeof d.text !== "string" || !d.text.trim() || sha256(d.text) !== d.passage_digest) bad("passage");
  const citation = json(d.citation), grant = json(d.grant), original_ids = json(d.original_ids), supersedes = json(d.supersedes), lineage = json(d.lineage);
  if (!isObj(citation) || !isObj(grant) || !Array.isArray(original_ids) || !Array.isArray(supersedes) || supersedes.some((x) => !matches(RECORD_ID, x))) bad("embedded JSON");
  assertContract("citation", citation);
  checkGrant(grant);
  if (!Array.isArray(lineage) || !lineage.length || lineage.some((x) => !matches(SOURCE_KEY, x)) || !lineage.includes(citation.source_id) || !lineage.includes(grant.source_id)) bad("lineage");
  if (!ACCESS.includes(d.access_class)) bad("access class");
  if (!matches(DIGEST, d.decision_digest) || !STATES.includes(d.source_state) || !CONFIDENCE.includes(d.confidence) || typeof d.family !== "string" || typeof d.injection_suspect !== "boolean" || typeof d.decision_checked !== "boolean") bad("labels");
  // A claim links passages about one question, so that a disagreement is shown and not ranked away.
  if (typeof d.claim !== "string" || (d.claim && !matches(RECORD_ID, d.claim)) || !(d.claim ? ["supports", "disputes"] : [""]).includes(d.stance)) bad("claim");
  if (!isUtc(d.valid_from) || !isUtc(d.review_expires_at)) bad("dates");
  return r;
}
/** The record as retrieval sees it. */
export function passageOf(r) {
  const d = r.data, citation = JSON.parse(d.citation);
  return {
    id: r.record_id, kind: "doc", topic: r.kind, title: r.title, text: d.text, digest: d.passage_digest, citation, candidate_id: r.provenance.candidate_id, lineage: JSON.parse(d.lineage), access_class: d.access_class, grant: JSON.parse(d.grant), source_state: d.source_state, confidence: d.confidence, ...(d.family ? { family: d.family } : {}), ...(d.claim ? { claim: d.claim, stance: d.stance } : {}),
    original_ids: JSON.parse(d.original_ids), supersedes: JSON.parse(d.supersedes), valid_from: d.valid_from, review_expires_at: d.review_expires_at, injection_suspect: d.injection_suspect, decision_checked: d.decision_checked, depends_on: r.depends_on,
  };
}
