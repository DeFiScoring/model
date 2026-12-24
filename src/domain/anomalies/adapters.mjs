// Conversions to and from the neighbouring modules. Nothing is imported from
// them: they are in unmerged pull requests, so the caller passes them in.
//
//   #26 src/validation/monitoring  alert ledger, incidents, inert delivery
//   #25 src/validation             bitemporal reads (`asKnown`)
//   #22 src/domain/replay          ingestion ledger
//   #21 src/domain/chains          canonical replay, reorganizations
import { assertContract } from "../../contracts/index.mjs";
import { compare, digest } from "../../lib/canonical.mjs";
import { DsiError } from "../../lib/errors.mjs";
import { ABSTAINED, CATEGORIES } from "./classify.mjs";
import { assertRecord, iso, recordDigest, subjectKey, time } from "./observation.mjs";

/** Times in #25 and #26 have whole seconds. Rounding up never makes a fact known earlier than it was. */
const second = (t) => iso(Math.ceil(time(t) / 1000) * 1000);

/** An alert rule for one subject and category: it opens on two verdicts in a row and closes on two without. */
export const alertRule = (subject, category) => ({ id: `anomaly:${subject}:${category}`, tenant: "synthetic", subject, direction: "above", trigger: "0.5", clear: "0.5", grace_s: 300, dwell: { breach: { ticks: 2, secs: 0 }, clear: { ticks: 2, secs: 0 } } });

/**
 * Engine events as readings for the alert ledger: 1 while the category holds
 * (first or further finding), 0 otherwise. An abstention is a gap: it neither
 * raises nor clears an alert. A restatement is a later revision of its tick.
 */
export function alertReadings(events, { subject, category }) {
  if (!CATEGORIES.includes(category) || category === "none" || ABSTAINED.includes(category)) throw new DsiError("usage", "category_cannot_alert");
  const revision = new Map(), out = [];
  const reading = (at, known_at, v) => {
    const n = revision.get(at) ?? -1; revision.set(at, n + 1);
    const held = v.category === category || (v.findings ?? []).some((f) => f.category === category), gap = !held && ABSTAINED.includes(v.category);
    return { at: second(at), known_at: second(known_at), revision: n + 1, value: gap ? null : held ? "1" : "0", status: gap ? "unavailable" : held ? "observed" : "observed_zero" };
  };
  for (const e of events) {
    if (e.subject !== subject) continue;
    if (e.kind === "verdict") out.push(reading(e.at, e.known_by, e)); else if (e.after) out.push(reading(e.at, e.known_by, e.after));
  }
  return out;
}

/** Alert history per subject and category, using #26 for state, incidents and delivery. `sink` must be its inert sink. */
export function simulateAlerts({ ledger, incidents, deliver }, events, { sink, categories = CATEGORIES.filter((c) => c !== "none" && !ABSTAINED.includes(c)) }) {
  const out = [];
  for (const subject of [...new Set(events.map((e) => e.subject))].sort(compare)) for (const category of categories) {
    const readings = alertReadings(events, { subject, category });
    if (!readings.some((r) => r.value === "1")) continue;
    const rule = alertRule(subject, category), entries = ledger(rule, readings);
    out.push({ rule, entries, incidents: incidents(rule, readings), outbox: deliver(rule, entries, sink) });
  }
  return out;
}

/** One reading for `asKnown` in #25. Null when it carries no value or its clock is impossible. */
export function toValidationObservation(o) {
  assertRecord(o);
  if (o.type !== "observation" || o.value === null || time(o.effective_at) % 1000 || time(o.effective_at) > time(o.first_known_at)) return null;
  return { id: o.id, entity: `${subjectKey(o)}|${o.provider}`, field: o.metric, value: o.value, unit: o.unit, as_of: iso(time(o.effective_at)), known_at: second(o.first_known_at), source: o.provider, revision: o.revision };
}

/** One item for the ingestion ledger of #22. Its revisions start at 1 and it has no status for an affirmed quiet period. */
export function toLedgerItem(o, { licence, owner }) {
  assertRecord(o);
  if (o.type !== "observation") throw new DsiError("usage", "not_an_observation");
  const status = o.status === "no_activity" ? "missing" : o.status;
  return { source_id: o.provider, partition: o.network, subject_id: o.subject, event_id: o.metric, observed_at: o.effective_at, source_revision: o.revision + 1, status, value: o.value, reason: o.value === null ? (o.status === "no_activity" ? "no_activity" : o.missing_reason) : null, raw_digest: recordDigest(o), chain_ref: o.block && { network: o.network, position: o.block.number, hash: o.block.hash }, upstream_group: o.upstream, licence, owner };
}

/**
 * Reorganizations found by the canonical replay of #21, as chain records. The
 * replay followed hash-linked headers, so the basis is `linked`. A halt is not
 * converted: a stopped projection proves nothing about the chain.
 */
export function chainRecords(replay, { network, source, upstream, known_at, block }) {
  const found = replay.snapshot().incidents.filter((i) => i.kind === "reorg");
  return found.map((i) => assertRecord({
    type: "chain", id: `chain.replay.reorg.${digest([network, i.ancestor, i.orphaned, i.replaced_by]).slice(0, 24)}`, network, event: "reorg", source, upstream, basis: "linked", block: block(i.replaced_by.at(-1)), ancestor: i.ancestor, orphaned: [...i.orphaned],
    effective_at: known_at(i), collected_at: known_at(i), first_known_at: known_at(i),
  }));
}

/** A verdict as shared evidence. It stays a candidate: nothing here admits it. */
export function toEvidence(verdict) {
  const e = {
    schema: "dsi.evidence.v1", id: `anomaly.${verdict.digest}`, kind: "computation", trust: "deterministic", admission: "candidate", classification: "public",
    summary: `Synthetic anomaly verdict: ${verdict.category}${verdict.cause ? ` (${verdict.cause})` : ""}`, content_digest: verdict.digest, citations: [],
    produced_by: { id: "dsi.anomalies", role: "data-integrity-analyst", kind: "tool" }, produced_at: verdict.at, parents: [...new Set(verdict.evidence.map((x) => x.id))].sort(compare).slice(0, 64),
  };
  assertContract("evidence", e);
  return e;
}
