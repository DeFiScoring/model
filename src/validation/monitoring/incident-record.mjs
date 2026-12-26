// From an incident of the alert timeline to the fact record that explain.mjs
// checks. Every number is copied from a reading that was known at `known_by`,
// and that reading is the evidence. A retracted incident gives a withdrawn
// record, so nothing can be explained from it.
import { compare, digest, utcMs } from "../kernel/canonical.mjs";
import { incidents } from "./timeline.mjs";

const later = (at, seconds) => new Date(utcMs(at) + seconds * 1000).toISOString().replace(".000Z", "Z");
/** The newest revision of the reading at one time, as it was known then. */
const readingAt = (readings, at, known_by) => readings.filter((r) => r.at === at && utcMs(r.known_at) <= utcMs(known_by)).sort((a, b) => b.revision - a.revision)[0] ?? null;

/**
 * quantity: { unit, decimals, labels: { opened, cleared, trigger, clear, series } } names what was measured. The record
 * may be shown for max_age_s after `known_by`; after that it has to be built again, so a later correction is not missed for longer. Returns null when the incident was not known at `known_by`.
 */
export function incidentRecord({ rule, readings, known_by, incident, subject_name, quantity, max_age_s }) {
  const known = readings.filter((r) => utcMs(r.known_at) <= utcMs(known_by)), found = known.length ? incidents(rule, known).find((i) => i.id === incident) : null;
  if (!found) return null;
  const L = quantity.labels, fields = {}, evidence = {}, base = { unit: quantity.unit, decimals: quantity.decimals };
  const cite = (id, as_of, stated) => { const content = { readings: Object.fromEntries(stated.map(([field, value]) => [field, { value, unit: quantity.unit, at: as_of }])) }; evidence[id] = { tenant: rule.tenant, subject: rule.subject, content, digest: digest(content), as_of, expires_at: later(known_by, max_age_s) }; };
  const put = (field, label, at) => {
    const r = at === null ? null : readingAt(known, at, known_by), value = r?.value ?? null;
    fields[field] = { label, value, ...base, evidence: r ? `reading.${field}` : null, ...(value === null ? {} : { series: { name: L.series, at } }) };
    if (r) cite(`reading.${field}`, at, value === null ? [] : [[field, value]]);
  };
  const time = (event) => found.entries.filter((e) => e.event === event && e.entry !== "retracted").at(-1)?.at ?? null, first = found.entries.map((e) => e.at).sort(compare)[0];
  put("opened", L.opened, time(found.opened_by) ?? first);
  fields.trigger = { label: L.trigger, value: rule.trigger, ...base, evidence: "rule" };
  if (found.status === "cleared") { put("cleared", L.cleared, time(found.cleared_by)); fields.clear = { label: L.clear, value: rule.clear, ...base, evidence: "rule" }; }
  cite("rule", fields.opened.series?.at ?? first, [["trigger", rule.trigger], ["clear", rule.clear]]);
  return { schema: "dsi.fact-record/1", tenant: rule.tenant, subject: rule.subject, subject_name, as_of: known_by, status: found.status === "retracted" ? "withdrawn" : "current", incident: { id: found.id, status: found.status, entries_digest: digest(found.entries) }, fields, evidence };
}
