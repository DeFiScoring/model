// Checks a generated explanation against a deterministic fact record.
//
// A draft is a list of typed claims with text. The checker recomputes what each
// claim says and compares it with the text. Text may use only the words listed
// here, field labels and the subject's name, so a statement that the checker
// cannot verify (advice, certainty, causes, other names, spelled-out numbers,
// an instruction copied from evidence) is refused without a list of bad words.
// A refused draft is replaced by the template; an unusable record has no
// explanation at all.
import { digest, seal, utcMs } from "../kernel/canonical.mjs";
import { q, isExact } from "../kernel/rational.mjs";

const WORDS = new Set("a an and as at by from in is it its of on the this to was were with value reading recorded current utc for".split(" "));
const RELATION = { below: ["is below", (a, b) => a.lt(b)], above: ["is above", (a, b) => a.gt(b)], equal: ["is equal to", (a, b) => a.eq(b)] };
const CHANGE = { rose: 1, fell: -1, unchanged: 0 };
const GAP = "is not available";

const group = (s) => s.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
/** The one accepted rendering of a field: its declared decimals, rounded half away from zero, with its unit. */
export function renderValue(f) {
  const [w, d] = q(f.value).toFixed(f.decimals, "half_away").split("."), neg = w.startsWith("-"), body = `${group(w.replace("-", ""))}${d ? `.${d}` : ""}`;
  return `${neg ? "-" : ""}${f.unit === "USD" ? "$" : ""}${body}${f.unit === "percent" ? "%" : ""}`;
}
const words = (s) => s.toLowerCase().match(/[\p{L}\p{M}]+/gu) ?? [];

/** Why a record cannot support any explanation. */
export function recordProblems(r, { tenant, now }) {
  if (r?.schema !== "dsi.fact-record/1" || !r.fields || !r.evidence || !Object.keys(r.fields).length) return ["record_invalid"];
  const p = new Set(), t = utcMs(now);
  if (r.tenant !== tenant) p.add("other_tenant");
  if (r.status !== "current") p.add(r.status === "withdrawn" ? "withdrawn" : "record_invalid");
  if (t === null || utcMs(r.as_of) === null || utcMs(r.as_of) > t) p.add("time_invalid");
  if (typeof r.subject_name !== "string" || !/^[\p{L}][\p{L} ]*$/u.test(r.subject_name)) p.add("record_invalid");
  for (const f of Object.values(r.fields)) {
    if (!/^[a-z][a-z ]*$/.test(f.label ?? "") || !["ratio", "USD", "percent", "points"].includes(f.unit) || !Number.isSafeInteger(f.decimals) || f.decimals < 0) p.add("field_invalid");
    if (f.value === null) continue;
    if (!isExact(f.value)) { p.add("field_invalid"); continue; }
    const e = Object.hasOwn(r.evidence, f.evidence) ? r.evidence[f.evidence] : null;
    if (!e) { p.add("evidence_missing"); continue; }
    if (e.tenant !== r.tenant) p.add("other_tenant");
    if (e.subject !== r.subject) p.add("evidence_for_other_subject");
    if (e.digest !== digest(e.content)) p.add("evidence_changed");
    if (utcMs(e.expires_at) === null || t === null || utcMs(e.expires_at) <= t) p.add("evidence_stale");
    if (utcMs(e.as_of) === null || utcMs(e.as_of) > utcMs(r.as_of)) p.add("evidence_after_record");
  }
  return [...p].sort();
}

function claimProblems(c, r) {
  const get = (n) => (typeof n === "string" && Object.hasOwn(r.fields, n) ? r.fields[n] : null);
  const names = { value: ["field"], gap: ["field"], relation: ["left", "right"], change: ["from", "to"] }[c?.type];
  if (!names || typeof c.text !== "string" || !c.text.trim()) return ["claim_invalid"];
  const fields = names.map((n) => get(c[n]));
  if (fields.some((f) => f === null)) return ["unknown_field"];
  const p = [], text = c.text.normalize("NFKC"), low = ` ${text.toLowerCase().replace(/[.,;:]+(?=\s|$)/g, "")} `;
  if (text !== c.text || /\p{Cf}|\p{Cc}/u.test(text)) p.push("unusual_characters");
  for (const f of fields) if (!low.includes(` ${f.label} `)) p.push("attribution_missing");
  const other = Object.values(r.fields).filter((f) => !fields.includes(f) && !fields.some((x) => x.label.includes(f.label)) && low.includes(` ${f.label} `));
  if (other.length) p.push("attribution_ambiguous");
  let phrase = "";
  if (c.type === "gap") { if (fields[0].value !== null) p.push("field_is_available"); phrase = GAP; }
  else if (fields.some((f) => f.value === null)) return [...p, "field_withheld"];
  else if (c.type === "relation") {
    const op = Object.hasOwn(RELATION, c.op) ? RELATION[c.op] : null;
    if (!op) return [...p, "claim_invalid"];
    if (fields[0].unit !== fields[1].unit) p.push("units_differ"); else if (!op[1](q(fields[0].value), q(fields[1].value))) p.push("relation_false");
    phrase = op[0];
    if (low.indexOf(fields[0].label) > low.indexOf(phrase) || low.lastIndexOf(fields[1].label) < low.indexOf(phrase)) p.push("relation_reversed");
  } else if (c.type === "change") {
    if (!Object.hasOwn(CHANGE, c.direction)) return [...p, "claim_invalid"];
    if (fields[0].unit !== fields[1].unit) p.push("units_differ"); else if (q(fields[1].value).cmp(q(fields[0].value)) !== CHANGE[c.direction]) p.push("change_false");
    phrase = c.direction;
    if (low.indexOf(` ${fields[0].label} `) > low.indexOf(` ${fields[1].label} `)) p.push("change_reversed");
  }
  if (phrase && low.split(` ${phrase} `).length !== 2) p.push("wording_missing");
  // Numbers: exactly the renderings of the fields of this claim, in order, and nothing else with a digit in it.
  const shown = text.split(/\s+/).map((t) => t.replace(/[.,;:]+$/, "")).filter((t) => /\p{N}/u.test(t)), want = c.type === "gap" ? [] : fields.map(renderValue);
  if (shown.length !== want.length || shown.some((t, i) => t !== want[i])) p.push("unsupported_number");
  if (/[^\p{L}\p{M}\p{N}\s.,$%-]/u.test(text)) p.push("unusual_characters");
  const allowed = new Set([...WORDS, ...words(phrase), ...words(r.subject_name), ...fields.flatMap((f) => words(f.label))]);
  if (words(text.replace(/\S*\p{N}\S*/gu, " ")).some((w) => !allowed.has(w))) p.push("unsupported_words");
  return p;
}

const TITLE = (r) => ({ type: "header", text: `${r.subject_name}, as of ${r.as_of}.` });
/** The deterministic explanation: every field, in record order, with every gap stated. */
export function template(r) {
  return Object.entries(r.fields).map(([field, f]) => (f.value === null ? { type: "gap", field, text: `The ${f.label} ${GAP}.` } : { type: "value", field, text: `The ${f.label} is ${renderValue(f)}.` }));
}
const compose = (r, claims) => [TITLE(r), ...claims].map((c) => c.text).join(" ");

/**
 * draft: { record_digest, claims }. Result status:
 *   accepted  the draft passed every check
 *   fallback  the draft was refused and the template is shown instead
 *   withheld  the record itself cannot be explained; no number is shown
 */
export function explain(record, draft, { tenant, now }) {
  const done = (status, reasons, text) => seal({ schema: "dsi.explanation/1", status, reasons, text, record_digest: status === "withheld" ? null : digest(record) });
  let bad; try { bad = recordProblems(record, { tenant, now }); } catch { bad = ["record_invalid"]; }
  if (bad.length) return done("withheld", bad, "An explanation is not available for this result.");
  let reasons = [];
  if (draft?.record_digest !== digest(record)) reasons.push("draft_for_other_record");
  if (!Array.isArray(draft?.claims) || !draft.claims.length) reasons.push("draft_empty");
  else {
    draft.claims.forEach((c, i) => { let p; try { p = claimProblems(c, record); } catch { p = ["claim_invalid"]; } reasons.push(...p.map((x) => `${i}:${x}`)); });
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
