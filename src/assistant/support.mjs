// Judges how far a claim goes beyond the lines it quotes (#13). No check here asks a model.
//
//   judgeSupport(claim, evidence) -> { verdict: "withheld", reason }
//                                  | { verdict: "needs_review", questions: [code] }
//                                  | { verdict: "literal", questions: [] }
//
// "withheld": a fixed rule shows that the claim says something else, or more, than the evidence.
// "literal": the claim repeats one whole statement of the evidence, or states a value that the source assigns.
// Everything else needs a reader. A rule that finds nothing wrong is no proof that a claim is right.
import { claimProblem } from "./claims.mjs";
import { normalValue, statedValues } from "./values.mjs";

const squash = (s) => s.replace(/\s+/g, " ").trim();
const has = (re, s) => new RegExp(re.source, re.flags.replace("g", "")).test(s);
const all = (re, s) => [...s.matchAll(new RegExp(re.source, re.flags.includes("g") ? re.flags : `${re.flags}g`))];

/* --- units ------------------------------------------------------------- */
const UNITS = [
  ["ms", "milliseconds?|millis|msecs?|ms"], ["us", "microseconds?|µs|us"], ["s", "seconds?|secs?|s"], ["min", "minutes?|mins?"], ["h", "hours?|hrs?|h"], ["d", "days?"], ["wk", "weeks?"], ["mo", "months?"], ["yr", "years?"], ["blocks", "blocks?"], ["slots", "slots?"], ["epochs", "epochs?"],
  ["bps", "basis points?|bps|bips?"], ["pct", "percent(?:age points?)?|pct|%"], ["wei", "wei"], ["gwei", "gwei"], ["eth", "ether|eth"], ["ray", "rays?"], ["wad", "wads?"],
  ["kb", "kilobytes?|kb|kib"], ["mb", "megabytes?|mb|mib"], ["gb", "gigabytes?|gb|gib"], ["bytes", "bytes?"], ["bits", "bits?"], ["tokens", "tokens?"], ["shares", "shares?"], ["usd", "usd|dollars?|usdc|usdt"], ["eur", "eur|euros?"], ["cents", "cents?"],
];
const UNIT_WORD = UNITS.map(([, w]) => w).join("|");
const unitOf = (w) => UNITS.find(([, re]) => new RegExp(`^(?:${re})$`, "i").test(w))?.[0] ?? null;
const NUM = "\\d[\\d,_]*(?:\\.\\d+)?";
const plain = (n) => String(Number(n.replace(/[,_]/g, "")));

/** Every number of a text with the unit that stands next to it: "300 ms", "$5", ttl_ms = 300, "delaySeconds": 4. */
function quantities(text) {
  const out = [];
  for (const m of all(new RegExp(`(?<![\\w.])([$€])?(${NUM})(?:[\\s-]?(${UNIT_WORD})(?![\\w]))?`, "i"), text)) {
    let unit = m[1] === "$" ? "usd" : m[1] === "€" ? "eur" : m[3] ? unitOf(m[3]) : null;
    if (!unit) {
      // A name can carry the unit of its value: ttl_ms, delaySeconds, fee_bps.
      const name = /([A-Za-z_$][\w$]*)["'`]?\s*(?:[:=]|is|of|equals)\s*$/.exec(text.slice(Math.max(0, m.index - 80), m.index))?.[1] ?? "";
      const last = name.replace(/([a-z\d])([A-Z])/g, "$1_$2").split("_").filter(Boolean).at(-1) ?? "";
      unit = last && name !== last ? unitOf(last) : null;
      if (!unit) { const note = /^[^\S\n]*[,;]?[^\S\n]*(?:\/\/|#|--|\/\*)[^\S\n]*(?:in )?([A-Za-zµ%]+)/.exec(text.slice(m.index + m[0].length)); if (note) unit = unitOf(note[1]); }
    }
    out.push({ value: plain(m[2]), unit });
  }
  return out;
}
function unitCheck(claim, quote, cited) {
  for (const q of quantities(claim).filter((x) => x.unit)) {
    const near = quantities(quote).filter((x) => x.value === q.value), known = (near.some((x) => x.unit) ? near : quantities(cited).filter((x) => x.value === q.value)).map((x) => x.unit).filter(Boolean);
    if (known.length && !known.includes(q.unit)) return { reason: "unit_differs" };
    if (!known.length) return { question: "unit_not_in_evidence" };
  }
  return null;
}

/* --- chain, address, version -------------------------------------------- */
const CHAINS = [["ethereum", /\bethereum\b|\bmainnet\b|\bchain[_ ]?id\b\W{0,4}1\b/i], ["base", /\bBase\b(?! (?:fee|rate|url|class|case|unit|currency|asset|layer|amount|path|price)s?\b)|\bbase (?:mainnet|chain|network)\b|["'`]base["'`]|\b8453\b/], ["arbitrum", /\barbitrum\b|\b42161\b/i], ["optimism", /\bOptimism\b|\bOP mainnet\b|["'`]optimism["'`]|\bchain[_ ]?id\b\W{0,4}10\b/], ["polygon", /\bpolygon\b|\bchain[_ ]?id\b\W{0,4}137\b/i], ["avalanche", /\bavalanche\b|\b43114\b/i], ["bnb", /\bbnb (?:smart )?chain\b|\bbsc\b/i], ["gnosis", /\bgnosis\b/i], ["scroll", /\bScroll\b|["'`]scroll["'`]/], ["linea", /\blinea\b/i], ["zksync", /\bzksync\b/i], ["unichain", /\bunichain\b/i], ["mantle", /\bMantle\b/], ["blast", /\bBlast\b(?! radius)/], ["solana", /\bsolana\b/i], ["sepolia", /\bsepolia\b/i], ["holesky", /\bholesky\b/i], ["hoodi", /\bhoodi\b/i], ["fuji", /\bfuji\b/i], ["amoy", /\bamoy\b/i]];
const TESTNET = /\b(?:sepolia|holesky|hoodi|goerli|fuji|amoy|testnet|devnet)\b/i;
const chains = (s) => new Set(CHAINS.filter(([, re]) => re.test(s)).map(([n]) => n));
const versions = (s) => new Set(all(/\bv(\d+(?:\.\d+)*)\b/i, s).map((m) => m[1]));
function placeCheck(claim, quote, cited) {
  for (const [a] of all(/\b0x[\da-f]{4,64}\b/i, claim)) if (!cited.toLowerCase().includes(a.toLowerCase())) return { reason: "address_not_in_evidence" };
  const said = chains(claim), inQuote = chains(quote), inText = chains(cited);
  // "Base Sepolia" is a testnet. A claim about it must not turn into one about the main chain.
  if (has(TESTNET, quote) && !has(TESTNET, claim)) return { reason: "testnet_left_out" };
  for (const c of said) {
    if (inQuote.size ? !inQuote.has(c) : inText.size && !inText.has(c)) return { reason: "other_chain" };
    if (!inText.has(c)) return { reason: "chain_not_in_evidence" };
  }
  const v = versions(claim), vq = versions(quote), vt = versions(cited);
  for (const x of v) if (vq.size ? !vq.has(x) : !vt.has(x)) return { reason: "other_version" };
  if (said.size && !inQuote.size) return { question: "chain_not_in_quote" };
  if (!said.size && inText.size) return { question: "chain_left_out" };
  if (!v.size && vq.size) return { question: "version_left_out" };
  return null;
}

/* --- time ---------------------------------------------------------------- */
const MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];
const MONTH = MONTHS.map((m) => (m === "may" ? "May" : `[${m[0].toUpperCase()}${m[0]}]${m.slice(1, 3)}(?:${m.slice(3)})?`)).join("|");
const DATE = new RegExp(`\\b(\\d{4})-(\\d\\d)(?:-(\\d\\d))?\\b|\\b(?:(\\d{1,2}) )?(${MONTH})\\.?(?: (\\d{1,2}),?)? (\\d{4})\\b`, "g");
const dates = (s) => all(DATE, s).map((m) => ({ key: m[1] ? `${m[1]}-${m[2]}${m[3] ? `-${m[3]}` : ""}` : `${m[7]}-${String(MONTHS.findIndex((x) => x.startsWith(m[5].slice(0, 3).toLowerCase())) + 1).padStart(2, "0")}${m[4] ?? m[6] ? `-${(m[4] ?? m[6]).padStart(2, "0")}` : ""}`, before: s.slice(Math.max(0, m.index - 24), m.index).toLowerCase() }));
const START = /\b(?:since|from|after|starting|as of|beginning)(?: on| in)?\s*$/, END = /\b(?:until|till|before|by|through|up to|ending|expires?|expired|ended)(?: on| in| at)?\s*$/;
const PAST = /\b(?:deprecated|removed|superseded|retired|obsolete|no longer|formerly|previously|used to|until|expired|ended|withdrawn|replaced|legacy|sunset|decommissioned|dropped|was|were|had been|abandoned)\b/i;
const OVER = /\b(?:deprecated|removed|superseded|retired|obsolete|no longer|formerly|previously|used to|expired|withdrawn|replaced|sunset|decommissioned|abandoned)\b/i;
const NOW = /\b(?:currently|now|today|at present|presently|nowadays|still|latest|up to date|these days|as things stand|to this day)\b/i;
function timeCheck(claim, quote, cited) {
  const known = dates(cited);
  for (const d of dates(claim)) {
    const same = known.filter((k) => k.key.startsWith(d.key) || d.key.startsWith(k.key));
    if (!same.length) return { reason: "date_not_in_evidence" };
    if ((START.test(d.before) && same.every((k) => END.test(k.before))) || (END.test(d.before) && same.every((k) => START.test(k.before)))) return { reason: "time_direction_differs" };
  }
  if (has(OVER, quote) && !has(PAST, claim)) return { reason: "past_state_shown_as_present" };
  const order = /(\d{4}-\d\d-\d\d)\D{0,80}?\b(before|after|earlier than|later than)\b\D{0,80}?(\d{4}-\d\d-\d\d)/i.exec(claim);
  if (order && (/before|earlier/i.test(order[2]) ? order[1] >= order[3] : order[1] <= order[3])) return { reason: "order_of_dates_is_wrong" };
  if (has(NOW, claim) && !has(NOW, quote)) return { question: "present_state_not_shown" };
  if (has(/\b(?:before|after|first|then|later|earlier|prior to|followed by|precedes?|follows?)\b/i, claim)) return { question: "order_needs_a_reader" };
  return null;
}

/* --- arithmetic ------------------------------------------------------------ */
function arithmeticCheck(claim) {
  const n = (s) => Number(s.replace(/[,_]/g, "")), num = `\\$?(${NUM})`;
  const cmp = new RegExp(`${num}[^.\\d]{0,40}?\\b(?:is|are|was|were)?\\s*(greater|higher|larger|more|bigger|longer|above|less|lower|smaller|fewer|shorter|below)\\b(?: than)?[^.\\d]{0,40}?${num}`, "i").exec(claim);
  if (cmp && (/greater|higher|larger|more|bigger|longer|above/i.test(cmp[2]) ? n(cmp[1]) <= n(cmp[3]) : n(cmp[1]) >= n(cmp[3]))) return { reason: "comparison_is_wrong" };
  const move = new RegExp(`\\b(increase[sd]?|rose|raised?|raises|grew|went up|climbed|decrease[sd]?|fell|drop(?:s|ped)|reduced?|lower(?:s|ed)|went down|cut)\\b[^.\\d]{0,60}?from ${num}[^\\d]{0,20}? to ${num}`, "i").exec(claim);
  if (move && (/incr|rose|rais|grew|up|climb/i.test(move[1]) ? n(move[2]) >= n(move[3]) : n(move[2]) <= n(move[3]))) return { reason: "comparison_is_wrong" };
  return null;
}

/* --- strength of the statement --------------------------------------------- */
const CAUSE = /\b(?:because|causes?|caused|causing|caus(?:al|ation)|leads? to|led to|leading to|due to|owing to|results? in|resulted in|resulting in|as a result|therefore|thus|hence|consequently|thanks to|drives?|drove|driven by|triggered|triggering|makes? (?:it|them|users?|the \w+) \w+|explains?|responsible for|reason (?:for|that|why)|brought about|attributable|stems? from|stemmed from|so that|which is why|is why|prevents?|prevented|ensures?|forces?|forced)\b/i;
const ABSOLUTE = /\b(?:safe|safely|safety|secure|secured|security is|bug-free|flawless|guarantee[sd]?|guaranteed|proven|proves|risk-free|no risk|trustless|unhackable|battle-tested|bulletproof|sound|solid|robust|immune|invulnerable|free (?:of|from)|cannot be (?:hacked|exploited|drained|attacked|lost|stolen)|no (?:known |open |remaining |outstanding |critical |security )*(?:vulnerabilit(?:y|ies)|bugs?|issues?|flaws?|weakness(?:es)?|findings?|problems?|exploits?)|(?:fully|completely|entirely|thoroughly) \w+|clean bill|nothing to worry|certif(?:y|ies|ied)|endorse[sd]?|vouch\w*|signed off|all (?:of )?(?:the )?(?:contracts?|code|findings|issues))\b/i;
const AUDIT = /\baudit\w*|\bformal(?:ly)? verif\w*|\bpen(?:etration)?[- ]?test\w*|\bsecurity review\w*|\breviewers?\b|\bauditors?\b/i;
const AI = /\b(?:the (?:local |small |compact |language )?(?:model|assistant|network)|llms?|(?:language|embedding|local|quantized|\d+b) models?|qwen[\w.-]*|deepseek[\w.-]*|gemma[\w.-]*|devstral[\w.-]*|mistral[\w.-]*|llama[\w.-]*|gpt[\w.-]*|claude[\w.-]*|checkpoint)\b/i;
const ABILITY = /\b(?:can|could|able|capab\w*|supports?|supported|understands?|reasons?|knows?|solves?|outperforms?|beats?|better|best|accura\w*|reliab\w*|qualified|approved|correct\w*|perfect\w*|human|expert\w*|detects?|identif\w*|predicts?|writes?|speaks?|fluent\w*|handles?|remembers?|learns?|trained|matches|surpass\w*|suitable|ready|competent|proficient|excels?|masters?|never|always)\b/i;
const HEDGE = /\b(?:may|might|could|possibly|perhaps|likely|probably|appears?|seems?|suggests?|planned|plans?|proposed?|proposal|expected|intends?|intended|todo|draft|estimated?|assum(?:e|es|ed|ption|ing)|hypothes\w+|would|roughly|approximately|about|around|if|unless|when|except|provided|only|partial(?:ly)?|some|most|many|few|several|sample|subset|excluding|limited|out of scope|not covered)\b/i;
const NEG = /\b(?:not|never|no|none|nor|neither|without|cannot|\w+n't|isn’t|doesn’t)\b/i;
const NEG_LIKE = /\b(?:not|never|no|none|nor|neither|without|cannot|\w+n't|false|null|undefined|only|fails?|failed|refuses?|refused|rejects?|rejected|den(?:y|ies|ied)|disabled?|missing|absent|lacks?|empty|unknown|unavailable|excludes?|excluded|forbids?|forbidden|omits?|skips?|skipped|ignores?|ignored|blocks|blocked|un\w{4,}|in(?:valid|complete|eligible)|zero|out of scope|except)\b/i;
const EVERY = /\b(?:all|every|always|any|each|entire|whole|everything|everyone|anyone|in every case|universally|across the board)\b/i;
const DISAGREE = /\b(?:disagree\w*|conflict\w*|contradict\w*|differ\w*|whereas|while|but|however|although|dispute[sd]?|contested|inconsistent|mixed|unresolved|not agree|on the other hand|versus)\b/i;
const FACT_OF_RUN = /\b(?:in use|in service|operational|online|activated?|available to (?:users|customers|everyone)|goes? out|receiv(?:es|ing) traffic|serv(?:es|ing) (?:users|customers|traffic|requests)|rolled out|users (?:can|see|get|are)|customers (?:can|see|get|are)|running in|runs in production|has been released|is released|went out|turned on|switched on)\b/i;
const words = (re, s) => new Set(all(re, s).map((m) => m[0].toLowerCase()));

function strengthCheck(claim, quote, cited, contested) {
  if (has(CAUSE, claim) && !has(CAUSE, quote)) return { reason: "cause_not_in_evidence" };
  for (const w of words(ABSOLUTE, claim)) if (!quote.toLowerCase().includes(w)) return { reason: "assurance_overstated" };
  if (has(AUDIT, claim) && !has(AUDIT, quote)) return { reason: "assurance_overstated" };
  if (has(AI, claim) && has(ABILITY, claim)) for (const w of words(ABILITY, claim)) if (!words(ABILITY, quote).has(w)) return { reason: "model_ability_not_in_evidence" };
  if (has(FACT_OF_RUN, claim) && !has(FACT_OF_RUN, quote)) return { reason: "live_state_not_shown_by_source" };
  if (contested && !has(DISAGREE, claim)) return { reason: "disagreement_not_stated" };
  // The quote says that something is not so, and the claim drops the "not".
  if (has(NEG, quote) && !has(NEG_LIKE, claim)) return { reason: "negation_left_out" };
  const q = [];
  if (has(HEDGE, quote)) { const kept = words(HEDGE, claim); if ([...words(HEDGE, quote)].some((w) => !kept.has(w))) q.push("condition_or_doubt_left_out"); }
  if (has(NEG, claim) && !has(NEG_LIKE, quote)) q.push("negation_not_in_quote");
  if (has(EVERY, claim) && !has(EVERY, quote)) q.push("general_statement_from_one_case");
  if (has(AUDIT, claim)) q.push("scope_of_the_review");
  if (has(CAUSE, claim)) q.push("cause_needs_a_reader");
  return { questions: q };
}

/* --- literal support --------------------------------------------------------- */
const tokens = (s) => s.toLowerCase().replace(/[`"'*_]{1,2}(?=\w)|(?<=\w)[`"'*]{1,2}/g, "").match(/[\p{L}\p{N}_$]+(?:[.,]\d+)*/gu) ?? [];
const statements = (text) => text.split(/(?<=[.!?;])\s+|\n\s*\n|\n(?=\s*[-*#|])/).map((s) => tokens(s).join(" ")).filter(Boolean);
/** "`name` is value", with nothing else in the sentence. */
const VALUE_ONLY = /^(?:the (?:value|field|constant|flag|setting|column) )?`?([\w$.]+)`?(?: (?:field|flag|value|constant))? (?:is|equals|has the value|is set to) (`[^`]+`|"[^"]*"|-?[\d_,.]*\d|true|false|null)\.?$/i;
function literalSupport(claim, cited) {
  const own = tokens(claim).join(" ");
  if (own.split(" ").length >= 3 && cited.some((t) => statements(t).includes(own))) return true;
  const m = VALUE_ONLY.exec(squash(claim));
  if (!m) return false;
  const raw = m[2].replace(/^`|`$/g, ""), want = normalValue(raw) ?? JSON.stringify(raw);
  const given = new Set(cited.flatMap((t) => statedValues(Buffer.from(t), m[1]).map((v) => v.value)));
  return given.size === 1 && given.has(want);
}

/** evidence: Map(label -> { text, contested: [label] }), as in claimProblem(). */
export function judgeSupport(claim, evidence) {
  const withheld = (reason) => ({ verdict: "withheld", reason, questions: [] });
  const problem = claimProblem(claim, evidence);
  if (problem) return withheld(problem);
  const cited = claim.evidence.map((l) => evidence.get(l)), quote = squash(claim.quote), text = squash(claim.text);
  // The passages that hold the quote decide. Another cited passage can add words, but it is not what was quoted.
  const passages = cited.map((e) => e.text), body = passages.join("\n"), contested = cited.some((e) => e.contested.length > 0);
  if (!contested && literalSupport(text, passages)) return { verdict: "literal", questions: [] };
  const questions = new Set();
  for (const r of [placeCheck(text, quote, body), unitCheck(text, quote, body), timeCheck(text, quote, body), arithmeticCheck(text), strengthCheck(text, quote, body, contested)]) {
    if (r?.reason) return withheld(r.reason);
    if (r?.question) questions.add(r.question);
    for (const q of r?.questions ?? []) questions.add(q);
  }
  const numbers = (s) => new Set(all(new RegExp(NUM), s).map((m) => plain(m[0])));
  if ([...numbers(text)].some((n) => !numbers(quote).has(n))) questions.add("number_not_in_quote");
  if (contested) questions.add("sources_disagree");
  questions.add("does_the_claim_follow");
  return { verdict: "needs_review", questions: [...questions].sort() };
}
