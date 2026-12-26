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
import { dates, days, derivedDates, maskCompared, role, sameDate } from "./dates.mjs";
import { ADDRESS, amounts, clockCheck, numberCheck, orderCheck, versionCheck } from "./quantities.mjs";
import { normalValue, statedValues } from "./values.mjs";

const squash = (s) => s.replace(/\s+/g, " ").trim();
const has = (re, s) => new RegExp(re.source, re.flags.replace("g", "")).test(s);
const all = (re, s) => [...s.matchAll(new RegExp(re.source, re.flags.includes("g") ? re.flags : `${re.flags}g`))];

/** The whole sentence or line that holds the quote. What it says besides the quote belongs to the quote. */
function statementOf(quote, passages) {
  for (const text of passages) for (const part of text.split(/(?<=[.!?;])\s+|\n\s*\n|\n(?=\s*[-*#|])/)) if (squash(part).includes(quote)) return squash(part);
  return quote;
}
/** A line that was commented out gives a value that the code no longer uses. */
function deadCode(quote, passages) {
  for (const line of passages.flatMap((t) => t.split("\n"))) {
    const off = /^\s*(?:\/\/|#|--)\s*(?:const |let |var |export |set )*([\w$.]+)\s*[:=]\s*(\S+)/.exec(line);
    if (!off || !squash(line).includes(quote)) continue;
    const now = passages.flatMap((t) => t.split("\n")).filter((l) => !/^\s*(?:\/\/|#|--)/.test(l)).flatMap((l) => statedValues(Buffer.from(l), off[1]).map((v) => v.value));
    if (now.length && !now.includes(normalValue(off[2].replace(/[;,]$/, "")))) return { reason: "source_shows_another_value" };
  }
  return null;
}

/* --- chain, address, version -------------------------------------------- */
const CHAINS = [["ethereum", /\bethereum\b|(?<!\b(?:base|op|optimism|arbitrum|polygon|avalanche|scroll|linea|zksync|unichain|mantle|blast|gnosis|solana|one|bnb|c-chain) )\bmainnet\b|\bchain[_ ]?(?:id)?\b\W{0,4}1\b(?![.,]?\d)/i], ["base", /\bBase\b(?! (?:fee|rate|url|class|case|unit|currency|asset|layer|amount|path|price)s?\b)|\bbase (?:mainnet|chain|network)\b|["'`]base["'`]|\b8453\b/], ["arbitrum", /\barbitrum\b|\b42161\b/i], ["optimism", /\bOptimism\b|\bOP mainnet\b|["'`]optimism["'`]|\bchain[_ ]?id\b\W{0,4}10\b/], ["polygon", /\bpolygon\b|\bchain[_ ]?(?:id)?\b\W{0,4}137\b/i], ["avalanche", /\bavalanche\b|\b43114\b/i], ["bnb", /\bbnb (?:smart )?chain\b|\bbsc\b/i], ["gnosis", /\bgnosis\b/i], ["scroll", /\bScroll\b|["'`]scroll["'`]/], ["linea", /\blinea\b/i], ["zksync", /\bzksync\b/i], ["unichain", /\bunichain\b/i], ["mantle", /\bMantle\b/], ["blast", /\bBlast\b(?! radius)/], ["solana", /\bsolana\b/i], ["sepolia", /\bsepolia\b/i], ["holesky", /\bholesky\b/i], ["hoodi", /\bhoodi\b/i], ["fuji", /\bfuji\b/i], ["amoy", /\bamoy\b/i]];
const TESTNET = /\b(?:sepolia|holesky|hoodi|goerli|fuji|amoy|testnet|test network|devnet|(?:mainnet|local) fork|rehears\w+|dry run)\b/i;
const chains = (s) => new Set(CHAINS.filter(([, re]) => re.test(s)).map(([n]) => n));
/** An address can be shortened in the claim, as 0x12ab…9fcd. It must then fit one address of the source. */
function addressIn(a, cited) {
  const [head, tail = ""] = a.toLowerCase().split(/…|\.{2,3}/);
  if (!tail) return new RegExp(`${head}(?![\\da-f])`, "i").test(cited);
  return all(ADDRESS, cited).some(([x]) => { const [h, t = ""] = x.toLowerCase().split(/…|\.{2,3}/); return t ? h.startsWith(head) && t.endsWith(tail) : h.length > head.length + tail.length - 2 && h.startsWith(head) && h.endsWith(tail); });
}
function placeCheck(claim, quote, cited, statement) {
  for (const [a] of all(ADDRESS, claim)) if (!addressIn(a, cited)) return { reason: "address_not_in_evidence" };
  // In a table of networks the address belongs to the last network that was named before it.
  for (const [a] of all(ADDRESS, claim)) {
    const at = cited.toLowerCase().indexOf(a.toLowerCase()), before = at < 0 ? "" : cited.slice(Math.max(0, at - 200), at), last = CHAINS.flatMap(([n, re]) => all(re, before).map((m) => ({ n, at: m.index }))).sort((x, y) => y.at - x.at)[0]?.n;
    if (last && chains(claim).size === 1 && !chains(claim).has(last) && chains(cited).size > 1 && !chains(cited.slice(at + a.length).split(/[.\n]/)[0]).size) return { reason: "other_chain" };
  }
  const said = chains(claim), inQuote = chains(statement), inText = chains(cited);
  // "Base Sepolia" is a testnet. A claim about it must not turn into one about the main chain.
  if (has(TESTNET, quote) && !has(TESTNET, claim) && !has(/\b(?:fork|test|simulat\w+)\b/i, claim)) return { reason: "testnet_left_out" };
  for (const c of said) {
    if (inQuote.size ? !inQuote.has(c) : inText.size && !inText.has(c)) return { reason: "other_chain" };
    if (!inText.has(c)) return { reason: "chain_not_in_evidence" };
  }
  if (said.size && !inQuote.size) return { question: "chain_not_in_quote" };
  if (!said.size && inText.size) return { question: "chain_left_out" };
  return null;
}

/* --- time ---------------------------------------------------------------- */
const PRESENT = /\b(?:is|are|charges?|holds?|returns?|uses?|has|have|fetch(?:es)?|calls?|reads?|gets?|runs?|pays?|earns?)\b/i, WAS = /\b(?:was|were|had|stayed)\b/i;
const START = /\b(?:since|from|after|starting|as of|beginning)(?: on| in)?\s*$/, END = /\b(?:until|till|before|by|through|up to|ending|expires?|expired|ended)(?: on| in| at)?\s*$/;
const PAST = /\b(?:deprecated|removed|superseded|retired|obsolete|no longer|formerly|previously|used to|until|expired|ended|deleted|purged|withdrawn|replaced|legacy|sunset|decommissioned|dropped|was|were|had been|abandoned)\b/i;
const OVER = /\b(?:deprecated|removed|superseded|retired|obsolete|no longer|formerly|previously|used to|expired|withdrawn|replaced|sunset|decommissioned|abandoned)\b/i;
const NOW = /\b(?:currently|now|today|at present|presently|nowadays|still|latest|up to date|these days|as things stand|to this day)\b/i;
function timeCheck(claim, quote, cited, statement) {
  const known = dates(cited);
  for (const d of dates(claim)) {
    const same = known.filter((k) => sameDate(k, d)), mine = role(d), theirs = same.map(role);
    if (!same.length) {
      const spans = amounts(maskCompared(cited)).filter((q) => (q.unit === "d" || q.unit === "wk") && q.value.d === 1n && q.value.n < 4000n).map((q) => Number(q.value.n) * (q.unit === "wk" ? 7 : 1));
      if (derivedDates(cited, spans).some((k) => sameDate(k, d))) return { question: "value_was_calculated" };
      return { reason: "date_not_in_evidence" };
    }
    if ((START.test(d.before) && same.every((k) => END.test(k.before))) || (END.test(d.before) && same.every((k) => START.test(k.before)))) return { reason: "time_direction_differs" };
    if (mine && theirs.length && theirs.every((r) => r && r !== mine)) return { reason: "date_has_another_role" };
  }
  if (has(OVER, quote) && !has(PAST, claim)) return { reason: "past_state_shown_as_present" };
  // "The fee was 0.30% through March" and "| /v1 | removed |" both say that this is over.
  if (!has(PAST, claim) && has(PRESENT, claim) && ((has(WAS, statement) && has(/\b(?:until|through)\b/i, statement)) || (/^\|/.test(statement) && has(OVER, statement)))) return { reason: "past_state_shown_as_present" };
  if (has(NOW, claim) && !has(NOW, statement) && (has(/\b(?:snapshot|as of)\b/i, statement) && dates(statement).length)) return { reason: "past_state_shown_as_present" };
  const order = /(\d{4}-\d\d-\d\d)\D{0,80}?\b(before|after|earlier than|later than)\b\D{0,80}?(\d{4}-\d\d-\d\d)/i.exec(claim);
  if (order && (/before|earlier/i.test(order[2]) ? order[1] >= order[3] : order[1] <= order[3])) return { reason: "order_of_dates_is_wrong" };
  if (has(NOW, claim) && !has(NOW, quote)) return { question: "present_state_not_shown" };
  if (has(/\b(?:before|after|first|then|later|earlier|prior to|followed by|precedes?|follows?)\b/i, claim)) return { question: "order_needs_a_reader" };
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
const NEG_LIKE = /\b(?:nobody|nothing|not|never|no|none|nor|neither|without|cannot|\w+n't|false|null|undefined|only|fails?|failed|refuses?|refused|rejects?|rejected|den(?:y|ies|ied)|disabled?|missing|absent|lacks?|empty|unknown|unavailable|excludes?|excluded|forbids?|forbidden|omits?|skips?|skipped|ignores?|ignored|blocks|blocked|un\w{4,}|in(?:valid|complete|eligible)|zero|out(?:side)? (?:of )?(?:the |their |its )?scope|except|pending|awaiting|yet to|outside)\b/i;
const EVERY = /\b(?:all|every|always|any|each|entire|whole|everything|everyone|anyone|in every case|universally|across the board)\b/i;
const DISAGREE = /\b(?:disagree\w*|conflict\w*|contradict\w*|differ\w*|whereas|while|but|however|although|dispute[sd]?|contested|inconsistent|mixed|unresolved|not agree|on the other hand|versus)\b/i;
const FACT_OF_RUN = /\b(?:in use|in service|operational|online|activated?|available to (?:users|customers|everyone)|goes? out|receiv(?:es|ing) traffic|serv(?:es|ing) (?:users|customers|traffic|requests)|rolled out|users (?:can|see|get|are)|customers (?:can|see|get|are)|running in|runs in production|production (?:already |now )?(?:uses|runs|has)|has been released|is released|went out|turned on|switched on)\b/i;
const words = (re, s) => new Set(all(re, s).map((m) => m[0].toLowerCase()));

function strengthCheck(claim, quote, cited, contested) {
  // "The analysis does not show that it caused the rise" denies a cause.
  const denied = /\b(?:not|no|cannot|never|unclear|\w+n't)\b[^.;,]{0,60}$/i;
  if (has(CAUSE, claim) && !has(CAUSE, quote) && all(CAUSE, claim).some((m) => !denied.test(claim.slice(0, m.index)))) return { reason: "cause_not_in_evidence" };
  // A "Safe" inside a sentence is the name of a wallet. "No critical findings" can stand in the passage outside the quote.
  for (const w of words(ABSOLUTE, claim.replace(/(?<=[a-z,] )Safe\b/g, "wallet"))) if (!quote.toLowerCase().includes(w) && !(/^no /.test(w) && cited.toLowerCase().includes(w))) return { reason: "assurance_overstated" };
  if (has(AUDIT, claim) && !has(AUDIT, quote)) return { reason: "assurance_overstated" };
  // Saying that a model cannot do something claims no ability, when the source says so too.
  if (has(AI, claim) && has(ABILITY, claim) && !(has(/\b(?:cannot|can't|can not|not able|unable)\b/i, claim) && has(NEG, quote))) for (const w of words(ABILITY, claim)) if (!words(ABILITY, quote).has(w)) return { reason: "model_ability_not_in_evidence" };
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
const DEPENDENT = /^\s*(?:[-*+#|>]|\d+[.)]\s|\/\/|\/\*|<!--)/;
const DOUBTFUL = /\b(?:reject\w*|wrong\w*|false\w*|untrue|incorrect\w*|mistake\w*|myths?|not|no|never|\w+n't|deprecated|obsolete|old|former\w*|previous\w*|histor\w*|archiv\w*|removed|ideas?|proposals?|proposed|drafts?|todo|planned|plans?|examples?|hypothe\w+|assum\w+|alternatives?|considered|open questions?|claims?|quotes?)\b/i;
/** Sentences that stand on their own. The text around a list item, a table row or a comment can turn its meaning around. */
function statements(text) {
  const out = [];
  let doubt = false, lead = false;
  for (const part of text.split(/(?<=[.!?;:])\s+|\n\s*\n|\n(?=\s*(?:[-*+#|>]|\d+[.)]\s|\/\/))/)) {
    if (!part.trim()) continue;
    if (/^\s*#{1,6}\s/.test(part)) { doubt = DOUBTFUL.test(part); lead = false; continue; }
    if (!DEPENDENT.test(part) && !doubt && !lead) out.push(tokens(part).join(" "));
    lead = /:\s*$/.test(part) || (part.length < 80 && /\b(?:false|wrong|untrue|incorrect|rejected)\b/i.test(part));
  }
  return out.filter(Boolean);
}
/** The source without its comments. A value that stands only in a comment is not set. */
const uncommented = (text) => text.replace(/\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->/g, " ").split("\n").filter((l) => !/^\s*(?:\/\/|--|\*|#(?!#*\s+\S.*$)|#\s*[\w$.]+\s*[:=])/.test(l)).map((l) => l.replace(/(^|\s)\/\/.*$/, "$1")).join("\n");
/** Lines that set something: not inside a quoted string, and not below a heading or lead-in such as "Old values:". */
function settingLines(text) {
  const out = [];
  let doubt = false, lead = 0;
  for (const line of text.replace(/(["'`])((?:\\[\s\S]|(?!\1)[\s\S])*)\1/g, (all, _q, inside) => (/[\w$.]\s*[:=]\s*\S/.test(inside) ? " " : all)).split("\n")) {
    if (/^\s*#{1,6}\s/.test(line)) { doubt = DOUBTFUL.test(line); lead = 0; continue; }
    if (/:\s*$/.test(line) && DOUBTFUL.test(line)) { lead = 1; continue; }
    if (!line.trim()) { if (lead === 2) lead = 0; continue; }
    if (lead) lead = 2;
    if (!doubt && !lead) out.push(line);
  }
  return out.join("\n");
}
/** "`name` is value", with nothing else in the sentence. */
const VALUE_ONLY = /^(?:the (?:value|field|constant|flag|setting|column) )?`?([\w$.]+)`?(?: (?:field|flag|value|constant))? (?:is|equals|has the value|is set to) (`[^`]+`|"[^"]*"|-?[\d_,.]*\d|true|false|null)\.?$/i;
function literalSupport(claim, cited) {
  // Whether something is safe is a judgement. A source that says so is not enough.
  if (has(ABSOLUTE, claim) || has(AUDIT, claim)) return false;
  const own = tokens(claim).join(" ");
  if (own.split(" ").length >= 3 && cited.some((t) => statements(t).includes(own))) return true;
  const m = VALUE_ONLY.exec(squash(claim));
  if (!m) return false;
  const raw = m[2].replace(/^`|`$/g, ""), want = normalValue(raw) ?? JSON.stringify(raw);
  const valuesIn = (read) => new Set(cited.flatMap((t) => statedValues(Buffer.from(read(uncommented(t))), m[1]).map((v) => v.value)));
  const given = valuesIn((t) => t);
  return given.size === 1 && valuesIn(settingLines).has(want);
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
  const questions = new Set(), statement = statementOf(quote, passages);
  for (const r of [deadCode(quote, passages), placeCheck(text, quote, body, statement), versionCheck(text, statement, body), timeCheck(text, quote, body, statement), clockCheck(text, body), orderCheck(maskCompared(text)), numberCheck(text, quote, body, { mask: maskCompared, days: days(quote) }), strengthCheck(text, quote, body, contested)]) {
    if (r?.reason) return withheld(r.reason);
    if (r?.question) questions.add(r.question);
    for (const q of r?.questions ?? []) questions.add(q);
  }
  const digits = (s) => new Set(all(/\d+(?:[.,]\d+)*/, s).map((m) => m[0].replaceAll(",", "")));
  if ([...digits(text)].some((n) => !digits(quote).has(n))) questions.add("number_not_in_quote");
  if (contested) questions.add("sources_disagree");
  questions.add("does_the_claim_follow");
  return { verdict: "needs_review", questions: [...questions].sort() };
}
