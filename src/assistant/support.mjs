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
// A literal claim skips the reader, so this accepts a few exact forms and nothing else. Everything unclear goes to a reader.
/** The wording as it stands. Signs, comparison marks, units and capitals stay, because each can change the meaning. */
const wording = (s) => squash(s).replace(/`([^`]*)`/g, "$1").replace(/(?<![\w*])\*\*(?=\S)([^*]+)\*\*(?![\w*])/g, "$1").replace(/[.!]+$/, "").trim().replace(/^./u, (c) => c.toLowerCase());
const DEPENDENT = /^\s*(?:[-*+#|>]|\d+[.)]\s|\/\/|\/\*|<!--)/;
const DOUBTFUL = /\b(?:reject\w*|wrong\w*|false\w*|untrue|incorrect\w*|mistake\w*|myths?|not|no|never|\w+n't|deprecated|obsolete|outdated|stale|superseded|expired|old|former\w*|previous\w*|histor\w*|archiv\w*|removed|ideas?|proposals?|proposed|drafts?|todo|planned|plans?|examples?|hypothe\w+|assum\w+|suppose|imagine|alternatives?|considered|open questions?|claims?|quotes?|tests?|testing|testnets?|staging|dev|development|local|mocks?|fixtures?|samples?|if|unless|until|when|once|only)\b/i;
/** The next sentence can take back the one before it: "This is no longer true.", "But only on Base.", "It was changed in May." */
const POINTS_BACK = /^\s*["'(]?(?:this|that|these|those|the (?:above|previous|last|former)|but|however|though|although|except|unless|until|only|or|not|no longer|if)\b/i;
const takesBack = (next) => POINTS_BACK.test(next) || (/^\s*(?:it|they)\b/i.test(next) && (DOUBTFUL.test(next) || /\b(?:was|were|had|used|ended|changed|stopped)\b/i.test(next)));
/**
 * Whole sentences that stand on their own: nothing before or after them, and no heading above them, that could turn the meaning
 * around. After a question, a lead-in with a colon, a fragment or a doubtful sentence, the rest of the paragraph does not count.
 */
function statements(text) {
  const out = [];
  let heading = false, lead = false, first = true;
  for (const paragraph of text.split(/\n\s*\n/)) {
    const parts = paragraph.split(/(?<=[.!?;:])\s+|\n(?=\s*(?:[-*+#|>]|\d+[.)]\s|\/\/))/).filter((x) => x.trim());
    let doubt = lead;
    parts.forEach((part, i) => {
      if (/^\s*#{1,6}\s/.test(part)) { heading = DOUBTFUL.test(part); doubt = lead = false; first = false; return; }
      const next = parts[i + 1] ?? "", short = (x) => x.trim().split(/\s+/).length < 3;
      // A passage can begin or end in the middle of a sentence.
      const whole = /[.!]["')*`]*\s*$/.test(part) && !(first && /^\s*\p{Ll}/u.test(part));
      if (whole && !DEPENDENT.test(part) && !heading && !doubt && !(next && (short(next) || takesBack(next)))) out.push(wording(part));
      lead = /[:?]["')]*\s*$/.test(part);
      doubt ||= lead || short(part) || (part.length < 80 && DOUBTFUL.test(part));
      first = false;
    });
  }
  return out;
}
/** Comments say what a value is for. One that casts doubt ("Example, do not use") or that speaks about this name sends the value to a reader. */
const doubtfulComment = (text, name) => all(/\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->|(?:^|\s)(?:\/\/|#|--)[^\n]*/, text).some(([c]) => DOUBTFUL.test(c) || new RegExp(`(?<![\\w$])${escaped(name)}(?![\\w$])`, "i").test(c));
/** The source without its comments. A value that stands only in a comment is not set. */
const uncommented = (text) => text.replace(/\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->/g, " ").split("\n").filter((l) => !/^\s*(?:\/\/|--|\*|#(?!#*\s+\S.*$)|#\s*[\w$.]+\s*[:=])/.test(l)).map((l) => l.replace(/(^|\s)\/\/.*$/, "$1")).join("\n");
const CONTROL = /\b(?:if|else|elif|switch|case|for|while|do|catch|except|try|finally|when|function|def)\b|=>|\?/;
const indent = (l) => /^\s*/.exec(l)[0].length;
const escaped = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** True when one line does nothing but set the name to a value, nothing else in the passage changes it, and no block or heading around it limits it. */
function setsPlainly(text, name) {
  const n = escaped(name), lines = text.split("\n");
  if ((text.match(/`/g) ?? []).length % 2 || new RegExp(`(?<![\\w$.])${n}\\s*(?:\\+\\+|--|(?:[-+*/%&|^]|\\*\\*|<<|>>>?|&&|\\|\\||\\?\\?)=)|(?:\\+\\+|--)\\s*${n}(?![\\w$])|\\b(?:let|var)\\s+${n}(?![\\w$])`).test(text)) return false;
  const line = new RegExp(`^\\s*(?:export\\s+)?(?:const\\s+)?(["']?)${n}\\1\\s*[:=]\\s*(?:"[^"]*"|'[^']*'|-?[\\w.]+(?:\\s*\\*\\s*[\\w.]+)*)\\s*[,;]?\\s*$`);
  const at = lines.flatMap((l, i) => (line.test(l) ? [i] : []));
  if (at.length !== 1) return false;
  const i = at[0];
  // `name = 5;` without const is a step of a program, and a later step can change it.
  if (/=[^=].*;\s*$/.test(lines[i]) && !/\bconst\b/.test(lines[i])) return false;
  const above = lines.slice(0, i);
  // A template string that opened above and is still open holds text, not settings.
  if ((above.join("\n").match(/`/g) ?? []).length % 2) return false;
  let depth = indent(lines[i]);
  for (let k = i - 1, near = true; k >= 0; k--) {
    const l = above[k];
    if (!l.trim()) { near = false; continue; }
    if (indent(l) < depth) { depth = indent(l); if (CONTROL.test(l) || DOUBTFUL.test(l.replace(/[_-]/g, " "))) return false; }
    // A heading, a [section] or a lead-in of the same block.
    if (/^\s*(?:#{1,6}\s|\[)/.test(l)) return !DOUBTFUL.test(l.replace(/[_-]/g, " "));
    if (/:\s*$/.test(l) && (near || k === i - 2) && DOUBTFUL.test(l)) return false;
    if (k === i - 1 && CONTROL.test(l) && !/[;}]\s*$/.test(l)) return false;
  }
  // An indented line whose block starts above the passage: nobody can see what limits it.
  return depth === 0;
}
/** "`name` is value", with nothing else in the sentence. */
const VALUE_ONLY = /^(?:the (?:value|field|constant|flag|setting|column) )?`?([\w$.]+)`?(?: (?:field|flag|value|constant))? (?:is|equals|has the value|is set to) (`[^`]+`|"[^"]*"|-?[\d_,.]*\d|true|false|null)\.?$/i;
function literalSupport(claim, cited) {
  // Whether something is safe is a judgement. A source that says so is not enough.
  if (has(ABSOLUTE, claim) || has(AUDIT, claim)) return false;
  const own = wording(claim);
  if (own.split(" ").length >= 3 && cited.some((t) => statements(t).includes(own))) return true;
  const m = VALUE_ONLY.exec(squash(claim));
  if (!m) return false;
  const raw = m[2].replace(/^`|`$/g, ""), want = normalValue(raw) ?? JSON.stringify(raw), code = cited.map(uncommented);
  const given = new Set(code.flatMap((t) => statedValues(Buffer.from(t), m[1]).map((v) => v.value)));
  return given.size === 1 && given.has(want) && !cited.some((t) => t.includes(m[1]) && doubtfulComment(t, m[1])) && code.every((t) => !t.includes(m[1]) || setsPlainly(t, m[1]));
}

/** A number of the claim that the source has only with another sign, comparison or "about" mark. */
const signed = (s) => all(/(?<![\w.,])\d+(?:[.,]\d+)*/, s).map((m) => {
  const before = s.slice(0, m.index), mark = /(?:(?<!\w)[-+\u2212]|(?:[~\u2248\u2264\u2265]|(?<!=)[<>]=?)\s?)$/.exec(before)?.[0].trim() ?? "";
  return [m[0].replaceAll(",", ""), mark === "\u2212" ? "-" : mark];
});
function signsDiffer(claim, cited) {
  const there = signed(cited);
  return signed(claim).some(([n, mark]) => { const same = there.filter(([k]) => k === n); return same.length > 0 && !same.some(([, k]) => k === mark); });
}
/** True when most of the longer words of the claim do not occur in the cited passages, not even by their first letters. */
function newWords(claim, cited) {
  const long = [...new Set(all(/\p{L}{4,}/u, claim.toLowerCase()).map((m) => m[0]))], low = cited.toLowerCase();
  return long.length > 0 && long.filter((w) => !low.includes(w.slice(0, 5))).length * 2 > long.length;
}

/** evidence: Map(label -> { text, contested: [label] }), as in claimProblem(). */
export function judgeSupport(claim, evidence) {
  const withheld = (reason) => ({ verdict: "withheld", reason, questions: [] });
  const problem = claimProblem(claim, evidence);
  if (problem) return withheld(problem);
  const cited = claim.evidence.map((l) => evidence.get(l)), quote = squash(claim.quote), text = squash(claim.text);
  // The passages that hold the quote decide. Another cited passage can add words, but it is not what was quoted.
  const passages = cited.map((e) => e.text), body = passages.join("\n"), contested = cited.some((e) => e.contested.length > 0);
  const unchecked = cited.some((e) => e.unchecked === true);
  if (!contested && !unchecked && literalSupport(text, passages)) return { verdict: "literal", questions: [] };
  const questions = new Set(), statement = statementOf(quote, passages);
  for (const r of [deadCode(quote, passages), placeCheck(text, quote, body, statement), versionCheck(text, statement, body), timeCheck(text, quote, body, statement), clockCheck(text, body), orderCheck(maskCompared(text)), numberCheck(text, quote, body, { mask: maskCompared, days: days(quote) }), strengthCheck(text, quote, body, contested)]) {
    if (r?.reason) return withheld(r.reason);
    if (r?.question) questions.add(r.question);
    for (const q of r?.questions ?? []) questions.add(q);
  }
  const digits = (s) => new Set(all(/\d+(?:[.,]\d+)*/, s).map((m) => m[0].replaceAll(",", "")));
  if ([...digits(text)].some((n) => !digits(quote).has(n))) questions.add("number_not_in_quote");
  if (signsDiffer(text, body)) questions.add("sign_or_bound_differs");
  if (newWords(text, body)) questions.add("words_not_in_source");
  if (unchecked) questions.add("approval_not_checked");
  if (contested) questions.add("sources_disagree");
  questions.add("does_the_claim_follow");
  return { verdict: "needs_review", questions: [...questions].sort() };
}
