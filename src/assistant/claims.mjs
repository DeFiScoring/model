// Checks each model claim against its cited evidence (#13). No check here asks a model.
//
// A pass means: the evidence exists, the quote is in it, and every number and code name in the claim
// is in it. It does not prove that the claim follows from the quote. A reader still has to judge that.
const squash = (s) => s.replace(/\s+/g, " ").trim();
/* 1,300 is one number in prose. In [100,200] the comma separates two. */
const NUMBER = /(?<![[(,.\d])\d{1,3}(?:,\d{3})+(?:\.\d+)*(?![\d\]),])|\d+(?:\.\d+)*/g;
const COUNT = /\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|dozens?|hundreds?|thousands?|millions?|billions?|trillions?|half|double|triple|twice|thrice)\b/gi;
const CODE_NAME = /`([^`]+)`|\b([a-z]+(?:_[a-z0-9]+)+|[A-Z]+(?:_[A-Z0-9]+)+|[a-z]+(?:[A-Z][a-z0-9]*)+|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)\b/g;
const LIVE = /\b(?:live|deployed|deployments?|(?:in|on|to|for) prod(?:uction)?|production-ready|launched|shipped|released to (?:users|customers)|(?:currently|now|already|actively) (?:running|serving|enabled|active)|up and running)\b/i;
/* The only accepted way to mention a live state is to deny it directly. */
const NOT_LIVE = /\b(?:not|never|isn't|aren't)(?: (?:yet|currently|now))? (?:live|deployed|in production|launched|shipped)\b/gi;
const NEGATION = /\b(?:no|not|never|\w+n't|without|cannot|neither|nor|false|untrue|wrong|incorrect|doubt|deny|denies|only|until)\b/i;
/* `name` is true, live_route = null, "name" field is currently false. Up to two words may stand before the value. */
const VALUE = /(?:[`"]([\w.]+)[`"]|\b([a-z]+(?:_[a-z0-9]+)+|[a-z]+(?:[A-Z][a-z0-9]*)+))(?: (?:field|flag|value|property))?\s*(?:is|are|was|equals|=+|:)\s*((?:\w+\s+){0,2}?)`?(true|false|null)\b/g;
const SCORE = /\b(?:scor(?:es?|ed|ing)|grad(?:es?|ed|ing)|rat(?:ed|ings?)|probabilit(?:y|ies)|likelihood|risk level)\b/i;

const numbers = (s) => new Set((s.match(NUMBER) ?? []).map((n) => n.replaceAll(",", "")));
const literal = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** Finds a whole name, so `route` does not match inside `route_disabled`. */
const names = (text, name) => new RegExp(`${/^[\w$]/.test(name) ? "(?<![\\w$])" : ""}${literal(name)}${/[\w$]$/.test(name) ? "(?![\\w$])" : ""}`).test(text);
/** True for any mention of a live state that is not a plain denial, such as "is not live". */
function assertsLive(text) {
  const rest = text.replace(NOT_LIVE, " ");
  /* A second negation can turn the denial around: "it is wrong that this is not live". */
  return LIVE.test(rest) || (rest !== text && NEGATION.test(rest));
}

/** Returns null when the claim is supported, or a reason code. evidence: Map(label -> { text, contested: [label] }). */
export function claimProblem(claim, evidence) {
  const cited = claim.evidence.map((l) => evidence.get(l));
  if (!cited.length || cited.some((e) => !e)) return "unknown_evidence";
  const quote = squash(claim.quote);
  if (quote.length < 8 || !cited.some((e) => squash(e.text).includes(quote))) return "quote_not_in_evidence";
  /* Source code cannot show what is running, so an affirmative statement about it is never supported. */
  if (assertsLive(claim.text)) return "live_state_not_shown_by_source";
  const all = cited.map((e) => e.text).join("\n");
  if (SCORE.test(claim.text)) return "score_not_authorized";
  const have = numbers(all);
  for (const n of numbers(claim.text)) if (!have.has(n)) return "unsupported_number";
  const lower = all.toLowerCase();
  for (const [w] of claim.text.matchAll(COUNT)) if (!new RegExp(`\\b${w}\\b`, "i").test(lower)) return "unsupported_number";
  for (const m of claim.text.matchAll(CODE_NAME)) if (!names(all, m[1] ?? m[2])) return "unsupported_code_name";
  for (const [, quoted, bare, between, value] of claim.text.matchAll(VALUE)) {
    const key = quoted ?? bare;
    /* An assignment shows a value. A comparison such as === does not. */
    const states = (v) => new RegExp(`(?<![\\w$])${literal(key)}(?![\\w$])["'\`]?\\s*(?::|=(?![=>]))\\s*${v}`).test(all);
    if (/\b(?:not|never)\b/.test(between) ? states(`${value}\\b`) || !states("\\S") : !states(`${value}\\b`)) return "source_shows_another_value";
  }
  /* When admitted sources disagree, a claim has to show both sides. */
  for (const e of cited) if (e.contested.some((l) => !claim.evidence.includes(l))) return "one_sided_claim";
  return null;
}

/** Notes have no evidence, so a note that states a number or a live state is withheld. */
export const noteAllowed = (text) => !/\d/.test(text) && !assertsLive(text) && !SCORE.test(text);
