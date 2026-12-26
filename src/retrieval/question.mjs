// What a question asks for, read from its form alone: its parts, the names it uses and the kind of answer it needs.
// Every rule here can only make the retriever abstain or search more narrowly. None of them can support an answer.

const WH = "who|whom|whose|what|which|when|where|why|how|is|are|was|were|does|do|did|can|could|should|has|have|will|list|show|explain|describe|find";
const JOINT = new RegExp(`(?:\\?|;)\\s+(?=\\p{L})|,?\\s+(?:and|but)\\s+(?:also\\s+)?(?=(?:${WH})\\b)`, "giu");
const MAX_PARTS = 4;
/**
 * Splits "What does X charge, and who can change Y?" into its questions. Only a joint that is followed by a question
 * word counts, so "bridges and oracles" stays together. A part without two words of its own stays with the one before.
 */
export function partsOfQuestion(query) {
  const out = [];
  for (const p of query.split(JOINT).map((x) => x.trim()).filter(Boolean)) if (out.length && (p.match(/[\p{L}\p{N}]{3,}/gu) ?? []).length < 3) out[out.length - 1] += ` and ${p}`; else out.push(p);
  return out.length > 1 && out.length <= MAX_PARTS ? out : [query];
}

/**
 * One part often leaves the subject out: "Why did X stop, and how much was lost?". It gets the names of the part before.
 * The first part has none before it, so it gets those of the next part that has any.
 */
export function withSubject(parts) {
  let last = parts.map(namesIn).find((n) => n.length) ?? [];
  // The borrowed names are searched for and required. They are no words that a passage covers, because then a passage
  // about the name alone would seem to answer.
  return parts.map((text) => { const own = namesIn(text); if (own.length) last = own; return { text, names: last, search: own.length || !last.length ? text : `${text} ${last.map((n) => n.join(" ")).join(" ")}` }; });
}

const MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December", PLAIN = new RegExp(`^(?:I|A|${WH}|${MONTHS})$`, "iu");
/**
 * Names that an answer has to be about: a word with a capital inside the sentence, a word with a digit such as "V3", and
 * a numbered thing such as "audit 2". Returned as word lists in lower case.
 */
export function namesIn(query) {
  const names = new Map(), add = (...ws) => { const k = ws.map((w) => w.toLowerCase()); names.set(k.join(" "), k); };
  for (const sentence of query.replace(/["`][^"`]*["`]/g, " ").split(/[.?!;]\s+/)) {
    const ws = sentence.match(/[\p{L}\p{N}_$]+/gu) ?? [];
    ws.forEach((w, i) => {
      const next = ws[i + 1] ?? "";
      if (/^\p{L}{3,}$/u.test(w) && /^\d{1,3}$/.test(next) && !PLAIN.test(w) && !/^(?:in|on|at|to|by|for|than|over|under|about|the|top|last|first|next|of|day|block)$/i.test(w)) add(w, next);
      else if (/^v\d+$/i.test(w)) add(w);
      else if (i > 0 && /^\p{Lu}[\p{L}]+$/u.test(w) && !PLAIN.test(w)) add(w);
    });
  }
  return [...names.values()];
}

const COUNT = "\\d[\\d.,]*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\\w+teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty(?:-\\w+)?|half|no|zero|none|hundred|thousand|million", NUMBER = new RegExp(`\\d|\\b(?:${COUNT}|twice|once)\\b`, "i");
const DATE = new RegExp(`\\b(?:${MONTHS})\\b|\\b\\d{4}\\b|\\b(?:day|week|month|year)s?\\b|\\b(?:after|before|until|once|when)\\b`, "i"), ORDINALS = ["second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];
/** Someone who can act: a role, or "by" with a name. */
const ACTOR = /\b(?:teams?|firms?|compan(?:y|ies)|councils?|daos?|committees?|multisigs?|guardians?|holders?|owners?|operators?|authors?|developers?|engineers?|reviewers?|auditors?|admin\w*|governance|members?|voters?|keepers?|validators?|reporters?|signers?|treasury|people|person|anyone|everyone|nobody)\b|\bby (?:the )?\p{Lu}/iu;
const sentences = (t) => t.split(/(?<=[.!?])\s+/), root = (w) => w.toLowerCase().replace(/(?:ies|es|s|y)$/, "");
/** "how many borrowers": the count has to stand next to one of these words, in one sentence. */
function counts(phrase) {
  const nouns = phrase.split(/\s+/).filter((w) => w.length > 2).map(root), number = new RegExp(`^(?:${COUNT})$`, "i");
  return (text) => sentences(text).some((s) => { const ws = s.match(/[\p{L}\p{N}.,]*[\p{L}\p{N}]/gu) ?? []; return ws.some((w, i) => nouns.includes(root(w)) && [...ws.slice(Math.max(0, i - 5), i), ...ws.slice(i + 1, i + 4)].some((x) => number.test(x))); });
}
const ASKS = [
  [/\bhow (?:much|long|old|often|large|big|high|fast)\b|\bwhat (?:share|percentage|proportion|number|fraction)\b/i, () => (t) => NUMBER.test(t)],
  [/\bhow many ((?:(?!(?:did|do|does|is|are|was|were|has|have|had|can|could|must|should|will|of|in|on|at|before|after|per|to)\b)[\p{L}\p{N}-]+ ?){1,4})/iu, (m) => counts(m[1])],
  [/^\W*(?:when|(?:on |by |since )?what (?:date|day))\b(?! .{0,40}\b(?:it|they)\b)/i, () => (t) => DATE.test(t)],
  [/^\W*(?:who|whom|whose)\b/i, () => (t) => ACTOR.test(t)],
  // The answer is a name. The passage has to use the word that was asked for, or say by whom.
  [/\bwhich (firm|company|team|person|auditor|engineer|developer|reviewer|exchange|provider|bank|custodian)\b/i, (m) => (t) => new RegExp(`\\b${m[1]}s?\\b`, "i").test(t) || /\bby \p{Lu}/u.test(t)],
  // "first" is often an adverb, so it is not on the list.
  [new RegExp(`\\b(${ORDINALS.join("|")})\\b`, "i"), (m) => (t) => new RegExp(`\\b(?:${m[1]}|${ORDINALS.indexOf(m[1].toLowerCase()) + 2})\\b`, "i").test(t)],
];
/** A test that a passage must pass to answer the question, or null. A passage without a number cannot say how many. */
export function answerForm(query) {
  const tests = ASKS.flatMap(([q, make]) => { const m = q.exec(query); return m ? [make(m)] : []; });
  return tests.length ? (text) => tests.every((t) => t(text)) : null;
}
