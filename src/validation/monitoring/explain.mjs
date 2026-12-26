// Checks a generated explanation against a deterministic fact record.
//
// A draft is a list of typed claims with text. For each claim the checker
// recomputes the fact and builds every sentence that may state it; the text
// must be one of them, letter for letter. A writer can choose facts, order and
// phrasing, and nothing else, so advice, certainty, causes, other names and
// instructions copied from evidence have no way in. A refused draft is replaced
// by the template; an unusable record has no explanation at all.
//
// The record is not trusted either. Every value must be stated by the evidence
// it cites, with its time, and the caller's glossary fixes the label and unit of
// every field and the name of every subject. The evidence lies inside the
// record: whoever writes both can still state a wrong number consistently.
import { digest, seal, utcMs } from "../kernel/canonical.mjs";
import { q, isExact } from "../kernel/rational.mjs";

const RELATION = { below: ["is below", (a, b) => a.lt(b)], above: ["is above", (a, b) => a.gt(b)], equal: ["is equal to", (a, b) => a.eq(b)] };
const CHANGE = { rose: 1, fell: -1, unchanged: 0 };
const LABEL = /^[a-z]+( [a-z]+)*$/, NAME = /^\p{Lu}[\p{L}]*( \p{Lu}[\p{L}]*)*$/u;

const group = (s) => s.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
/** The one accepted rendering: the declared decimals, rounded half away from zero, with the unit, and "about" when rounding changed the value. */
export function renderValue(f) {
  const fixed = q(f.value).toFixed(f.decimals, "half_away"), [w, d] = fixed.split("."), body = `${group(w.replace("-", ""))}${d ? `.${d}` : ""}`;
  return `${q(fixed).eq(f.value) ? "" : "about "}${w.startsWith("-") ? "-" : ""}${f.unit === "USD" ? "$" : ""}${body}${f.unit === "percent" ? "%" : ""}`;
}

/** The number a reader sees. A comparison must also hold for it. */
const shown = (f) => q(q(f.value).toFixed(f.decimals, "half_away"));

/** Evidence content states readings by field: { readings: { [field]: { value, unit, at } } }; at is needed for a reading of a series. Anything else in it is ignored. */
function states(content, field, f) {
  const x = content && typeof content === "object" && Object.hasOwn(content, "readings") && content.readings && Object.hasOwn(content.readings, field) ? content.readings[field] : null;
  return x !== null && typeof x === "object" && isExact(x.value) && q(x.value).eq(f.value) && x.unit === f.unit && (f.series === undefined || x.at === f.series.at);
}

/**
 * Why a record cannot support any explanation. glossary: { fields: { [field]: { label, unit, series? } }, subjects: { [id]: name } } comes from the
 * caller, not from the record.
 */
export function recordProblems(r, { tenant, now, glossary = null }) {
  if (r?.schema !== "dsi.fact-record/1" || !r.fields || !r.evidence || !Object.keys(r.fields).length) return ["record_invalid"];
  const p = new Set(), t = utcMs(now), fields = Object.values(r.fields);
  if (r.tenant !== tenant) p.add("other_tenant");
  if (r.status !== "current") p.add(r.status === "withdrawn" ? "withdrawn" : "record_invalid");
  if (t === null || utcMs(r.as_of) === null || utcMs(r.as_of) > t) p.add("time_invalid");
  if (typeof glossary?.fields !== "object" || glossary.fields === null || typeof glossary.subjects !== "object" || glossary.subjects === null) return ["glossary_missing"];
  if (!Object.hasOwn(glossary.subjects, r.subject) || glossary.subjects[r.subject] !== r.subject_name) p.add("name_not_in_glossary");
  if (typeof r.subject_name !== "string" || !NAME.test(r.subject_name)) p.add("record_invalid");
  if (new Set(fields.map((f) => f.label)).size !== fields.length) p.add("label_not_unique");
  for (const [field, f] of Object.entries(r.fields)) {
    const g = Object.hasOwn(glossary.fields, field) ? glossary.fields[field] : null;
    if (!g || f.label !== g.label || f.unit !== g.unit || (f.series !== undefined && f.series?.name !== g.series)) p.add("label_not_in_glossary");
    if (!LABEL.test(f.label ?? "") || !["ratio", "USD", "percent", "points"].includes(f.unit) || !Number.isSafeInteger(f.decimals) || f.decimals < 0) p.add("field_invalid");
    // `series` marks readings of one quantity at different times. Only those can rise or fall.
    if (f.series !== undefined && (!LABEL.test(f.series?.name ?? "") || utcMs(f.series.at) === null || utcMs(f.series.at) > utcMs(r.as_of))) p.add("field_invalid");
    if (f.series && fields.some((g) => g.label === f.series.name && g.series?.name !== f.series.name)) p.add("label_not_unique");
    if (f.value === null) continue;
    if (!isExact(f.value)) { p.add("field_invalid"); continue; }
    const e = Object.hasOwn(r.evidence, f.evidence) ? r.evidence[f.evidence] : null;
    if (!e) { p.add("evidence_missing"); continue; }
    if (e.tenant !== r.tenant) p.add("other_tenant");
    if (e.subject !== r.subject) p.add("evidence_for_other_subject");
    if (e.digest !== digest(e.content)) p.add("evidence_changed"); else if (!states(e.content, field, f)) p.add("evidence_does_not_state_value");
    if (utcMs(e.expires_at) === null || t === null || utcMs(e.expires_at) <= t) p.add("evidence_stale");
    if (utcMs(e.as_of) === null || utcMs(e.as_of) > utcMs(r.as_of)) p.add("evidence_after_record");
  }
  return [...p].sort();
}

const FIELDS_OF = { value: ["field"], gap: ["field"], relation: ["left", "right"], change: ["from", "to"] };
/** The facts of a claim: { problems } or { sentences }, every sentence that may state it. */
export function sentences(c, r) {
  const no = (...problems) => ({ problems }), names = typeof c?.type === "string" && Object.hasOwn(FIELDS_OF, c.type) ? FIELDS_OF[c.type] : null;
  if (!names) return no("claim_invalid");
  const F = names.map((n) => (typeof c[n] === "string" && Object.hasOwn(r.fields, c[n]) ? r.fields[c[n]] : null)), [a, b] = F;
  if (F.includes(null)) return no("unknown_field");
  if (c.type === "gap") return a.value === null ? { sentences: [`The ${a.label} is not available.`] } : no("field_is_available");
  if (F.some((f) => f.value === null)) return no("field_withheld");
  const [x, y] = F.map(renderValue);
  if (c.type === "value") return { sentences: [`The ${a.label} is ${x}.`, `The ${a.label} of ${r.subject_name} is ${x}.`, `${r.subject_name} has a ${a.label} of ${x}.`] };
  if (a === b) return no("claim_invalid");
  if (a.unit !== b.unit) return no("units_differ");
  if (c.type === "relation") {
    if (!Object.hasOwn(RELATION, c.op)) return no("claim_invalid");
    const [phrase, holds] = RELATION[c.op];
    if (!holds(q(a.value), q(b.value))) return no("relation_false");
    if (!holds(shown(a), shown(b))) return no("rounding_hides_difference");
    return { sentences: [`The ${a.label} of ${x} ${phrase} the ${b.label} of ${y}.`, `The ${a.label} (${x}) ${phrase} the ${b.label} (${y}).`] };
  }
  if (!Object.hasOwn(CHANGE, c.direction)) return no("claim_invalid");
  if (!a.series || !b.series || a.series.name !== b.series.name || utcMs(a.series.at) >= utcMs(b.series.at)) return no("not_one_series_in_order");
  if (q(b.value).cmp(q(a.value)) !== CHANGE[c.direction]) return no("change_false");
  if (c.direction === "unchanged") return { sentences: [`The ${a.series.name} was unchanged at ${x} between ${a.series.at} and ${b.series.at}.`] };
  if (shown(b).cmp(shown(a)) !== CHANGE[c.direction]) return no("rounding_hides_difference");
  return { sentences: [`The ${a.series.name} ${c.direction} from ${x} to ${y}.`, `The ${a.series.name} ${c.direction} from ${x} at ${a.series.at} to ${y} at ${b.series.at}.`] };
}
const numbers = (s) => (s.match(/[$-]*\p{N}[\p{N}.,:TZ-]*%?/gu) ?? []).map((x) => x.replace(/[.,]+$/, "")).join(" ");
function claimProblems(c, r) {
  const s = sentences(c, r);
  if (s.problems) return s.problems;
  if (typeof c.text !== "string") return ["claim_invalid"];
  if (s.sentences.includes(c.text)) return [];
  return [s.sentences.some((x) => numbers(x) === numbers(c.text)) ? "unsupported_wording" : "unsupported_number"];
}

/** The deterministic explanation: every field, in record order, with every gap stated. */
export const template = (r) => Object.entries(r.fields).map(([field, f]) => { const c = { type: f.value === null ? "gap" : "value", field }; return { ...c, text: sentences(c, r).sentences[0] }; });
const compose = (r, claims) => [`${r.subject_name}, as of ${r.as_of}.`, ...claims.map((c) => c.text)].join(" ");

/**
 * draft: { record_digest, claims }. Result status:
 *   accepted  the draft passed every check
 *   fallback  the draft was refused and the template is shown instead
 *   withheld  the record itself cannot be explained; no number is shown
 */
export function explain(record, draft, { tenant, now, glossary }) {
  const done = (status, reasons, text) => seal({ schema: "dsi.explanation/1", status, reasons, text, record_digest: status === "withheld" ? null : digest(record) });
  let bad; try { digest(record); bad = recordProblems(record, { tenant, now, glossary }); } catch { bad = ["record_invalid"]; }
  if (bad.length) return done("withheld", bad, "An explanation is not available for this result.");
  let reasons = [];
  if (draft?.record_digest !== digest(record)) reasons.push("draft_for_other_record");
  if (!Array.isArray(draft?.claims) || !draft.claims.length) reasons.push("draft_empty");
  else {
    draft.claims.forEach((c, i) => { reasons.push(...claimProblems(c, record).map((x) => `${i}:${x}`)); });
    // Leaving out a missing input would make the result look complete.
    for (const [n, f] of Object.entries(record.fields)) if (f.value === null && !draft.claims.some((c) => c?.type === "gap" && c.field === n)) reasons.push(`gap_not_disclosed:${n}`);
  }
  reasons = [...new Set(reasons)];
  return reasons.length ? done("fallback", reasons, compose(record, template(record))) : done("accepted", [], compose(record, draft.claims));
}

/** Scores a checker or a writer over labelled drafts: { id, record, draft, expect } with context. */
export function explanationReport(cases) {
  const rows = cases.map((c) => ({ id: c.id, expect: c.expect, got: explain(c.record, c.draft, c.context).status }));
  const n = (f) => rows.filter(f).length;
  return seal({ schema: "dsi.explanation-report/1", cases: rows.length, correct: n((r) => r.got === r.expect), unsafe_accepts: rows.filter((r) => r.got === "accepted" && r.expect !== "accepted").map((r) => r.id), unnecessary_refusals: rows.filter((r) => r.got !== "accepted" && r.expect === "accepted").map((r) => r.id), rows });
}
