// Checks each model claim against its cited evidence (#13). No check here asks a model.
//
// A pass means: the evidence exists, the quote is in it, and every number and code name in the claim
// is in it. It does not prove that the claim follows from the quote. A reader still has to judge that.
const squash = (s) => s.replace(/\s+/g, " ").trim();
const NUMBER = /\d+(?:[.,]\d+)*/g;
const COUNT = /\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|dozen|hundred|thousand|million|billion|half|double|twice)\b/gi;
const CODE_NAME = /`([^`]+)`|\b([a-z]+(?:_[a-z0-9]+)+|[A-Z]+(?:_[A-Z0-9]+)+|[a-z]+(?:[A-Z][a-z0-9]*)+)\b/g;
const LIVE = /\b(?:live|deployed|deployment|in production|production-ready|launched|shipped|currently (?:running|serving|enabled))\b/i;
const NEGATED = /\b(?:not(?! (?:only|just|merely))|no|never|isn't|aren't|without|cannot|neither)\b/i;
/* `name` is true, live_route = null, "name" field is false */
const VALUE = /(?:[`"]([\w.]+)[`"]|\b([a-z]+(?:_[a-z0-9]+)+|[a-z]+(?:[A-Z][a-z0-9]*)+))(?: (?:field|flag|value|property))?\s*(?:is set to|set to|is|are|equals|=|:)\s*`?(not )?(true|false|null)\b/g;

const SCORE = /\b(?:scores?|grades?|ratings?|probabilit(?:y|ies)|likelihood|risk level)\b/i;
const numbers = (s) => new Set((s.match(NUMBER) ?? []).map((n) => n.replaceAll(",", "")));

/** Each clause that mentions a live state must negate it before the mention. */
const assertsLive = (text) => text.split(/[,;.:]\s|\b(?:but|and|while|although)\b/i).some((c) => { const m = LIVE.exec(c); return m && !NEGATED.test(c.slice(0, m.index)); });

/** Returns null when the claim is supported, or a reason code. evidence: Map(label -> { text, contested: [label] }). */
export function claimProblem(claim, evidence) {
  const cited = claim.evidence.map((l) => evidence.get(l));
  if (!cited.length || cited.some((e) => !e)) return "unknown_evidence";
  const quote = squash(claim.quote);
  if (quote.length < 8 || !cited.some((e) => squash(e.text).includes(quote))) return "quote_not_in_evidence";
  /* Source code cannot show what is running, so an affirmative statement about it is never supported. */
  if (assertsLive(claim.text)) return "live_state_not_shown_by_source";
  const all = cited.map((e) => e.text).join("\n");
  if (SCORE.test(claim.text) && (claim.text.match(NUMBER) || /\b(?:grade|rating) (?:of )?[A-F][+-]?\b/.test(claim.text))) return "score_not_authorized";
  const have = numbers(all);
  for (const n of numbers(claim.text)) if (!have.has(n)) return "unsupported_number";
  const lower = all.toLowerCase();
  for (const [w] of claim.text.matchAll(COUNT)) if (!new RegExp(`\\b${w}\\b`, "i").test(lower)) return "unsupported_number";
  for (const m of claim.text.matchAll(CODE_NAME)) if (!all.includes(m[1] ?? m[2])) return "unsupported_code_name";
  for (const [, quoted, bare, not, value] of claim.text.matchAll(VALUE)) {
    const key = quoted ?? bare;
    const states = (v) => new RegExp(`\\b${key.replaceAll(".", "\\.")}\\b["'\`]?\\s*[:=]+\\s*${v}\\b`).test(all);
    if (not ? states(value) : !states(value)) return "source_shows_another_value";
  }
  /* When admitted sources disagree, a claim has to show both sides. */
  for (const e of cited) if (e.contested.some((l) => !claim.evidence.includes(l))) return "one_sided_claim";
  return null;
}

/** Notes have no evidence, so a note that states a number or a live state is withheld. */
export const noteAllowed = (text) => !/\d/.test(text) && !assertsLive(text) && !SCORE.test(text);
