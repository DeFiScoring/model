// Reads amounts, clock times and versions out of a text and compares them exactly (#13). No floating point decides here.
//
// A number of a claim can be the number of the evidence, a correct conversion of it, a rounding, or the result of one
// step of arithmetic on numbers that the quote shows. Everything after the first is a question for the reader, because
// the fixed rules see that the number can be right and not that it is about the same thing. A number that has none of
// these origins is withheld.
const gcd = (a, b) => { let x = a < 0n ? -a : a, y = b; while (y) [x, y] = [y, x % y]; return x || 1n; };
const frac = (n, d = 1n) => { const s = d < 0n ? -1n : 1n, g = gcd(n, d * s); return { n: n * s / g, d: d * s / g }; };
const add = (a, b) => frac(a.n * b.d + b.n * a.d, a.d * b.d), neg = (a) => ({ n: -a.n, d: a.d }), sub = (a, b) => add(a, neg(b));
const mul = (a, b) => frac(a.n * b.n, a.d * b.d), div = (a, b) => (b.n === 0n ? null : frac(a.n * b.d, a.d * b.n)), abs = (a) => (a.n < 0n ? neg(a) : a);
const cmp = (a, b) => { const x = a.n * b.d - b.n * a.d; return x < 0n ? -1 : x > 0n ? 1 : 0; }, same = (a, b) => a.n === b.n && a.d === b.d;
const int = (n) => ({ n: BigInt(n), d: 1n }), ten = (k) => 10n ** BigInt(k);
/** "1,300.50", "86_400", "1.5e18". Returns null for a size that no source here means. */
function decimal(s) {
  const m = /^(\d+)(?:\.(\d+))?(?:e([+-]?\d{1,3}))?$/i.exec(s.replace(/[,_]/g, ""));
  if (!m || m[1].length > 90 || (m[2]?.length ?? 0) > 40 || Math.abs(Number(m[3] ?? 0)) > 90) return null;
  const v = frac(BigInt(m[1] + (m[2] ?? "")), ten(m[2]?.length ?? 0)), e = Number(m[3] ?? 0);
  return e < 0 ? frac(v.n, v.d * ten(-e)) : frac(v.n * ten(e), v.d);
}

/* name, words, dimension, size in the base unit of that dimension. A list of sizes: the word is used for both. */
const UNITS = [
  ["ms", "milliseconds?|millis|msecs?|ms", "time", [1000n]], ["us", "microseconds?|µs|us", "time", [1n]], ["s", "seconds?|secs?|s", "time", [1000000n]], ["min", "minutes?|mins?", "time", [60000000n]], ["h", "hours?|hrs?|h", "time", [3600000000n]], ["d", "days?", "time", [86400000000n]], ["wk", "weeks?", "time", [604800000000n]],
  ["mo", "months?", "month", [1n]], ["quarter", "quarters?", "month", [3n]], ["yr", "years?", "month", [12n]],
  ["blocks", "blocks?", "blocks", [1n]], ["slots", "slots?", "slots", [1n]], ["epochs", "epochs?", "epochs", [1n]],
  ["bps", "basis points?|bps|bips?", "ratio", [1n]], ["pct", "percent(?:age points?)?|pct|%", "ratio", [100n]],
  ["wei", "wei", "eth", [1n]], ["gwei", "gwei", "eth", [10n ** 9n]], ["eth", "ether|w?eth", "eth", [10n ** 18n]], ["ray", "rays?", "ray", [1n]], ["wad", "wads?", "wad", [1n]],
  ["kb", "kilobytes?|kb|kib|ki", "bytes", [1000n, 1024n]], ["mb", "megabytes?|mb|mib|mi", "bytes", [1000000n, 1048576n]], ["gb", "gigabytes?|gb|gib|gi", "bytes", [1000000000n, 1073741824n]], ["bytes", "bytes?", "bytes", [1n]], ["kbit", "kbits?|kbps|kilobits?", "bits", [1000n]], ["mbit", "mbits?|mbps|megabits?", "bits", [1000000n]], ["gbit", "gbits?|gbps|gigabits?", "bits", [1000000000n]], ["bits", "bits?", "bits", [1n]],
  ["tokens", "tokens?", "tokens", [1n]], ["shares", "shares?", "shares", [1n]], ["usd", "usd|dollars?|usdc|usdt", "usd", [100n]], ["cents", "cents?", "usd", [1n]], ["eur", "eur|euros?", "eur", [1n]],
];
const UNIT_WORD = UNITS.map(([, w]) => w).join("|"), UNIT = UNITS.map((u) => [new RegExp(`^(?:${u[1]})$`, "i"), u]);
const unitOf = (w) => UNIT.find(([re]) => re.test(w))?.[1] ?? null;
const SCALE = { thousand: 3, k: 3, million: 6, mn: 6, m: 6, billion: 9, bn: 9, b: 9, trillion: 12 };
const WORDS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(" ");
const TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split(" ");
const WORD = `(?:${TENS.join("|")})(?:[- ](?:${WORDS.slice(1, 10).join("|")}))?|${[...WORDS].reverse().join("|")}|a hundred|hundred|a dozen|dozen`;
const wordValue = (w) => { const p = w.toLowerCase().split(/[- ]/).filter((x) => x !== "a"); if (p[0] === "hundred") return 100; if (p[0] === "dozen") return 12; const t = TENS.indexOf(p[0]); return t < 0 ? WORDS.indexOf(p[0]) : (t + 2) * 10 + (p[1] ? WORDS.indexOf(p[1]) : 0); };
const DIGITS = "\\d[\\d_]*(?:,\\d{3}(?!\\d))*(?:\\.\\d+)?(?:e[+-]?\\d{1,3})?n?";
const AMOUNT = new RegExp(`(?<![\\w.])([$€])?(?:(${DIGITS})((?:\\s*\\*\\s*${DIGITS})*)|(?<![-])\\b(${WORD}|an?(?= (?:single )?(?:hour|minute|second|day|week|month|year)\\b))\\b)(?:\\s?(thousand|million|billion|trillion|bn|mn|[kKMB])(?![\\w]))?(?:[\\s-]?(?:single )?(${UNIT_WORD})(?![\\w]))?`, "giu");
/** Every amount of a text with its unit: "300 ms", "$5", "two weeks", 24 * 60 * 60, ttl_ms = 300, "delaySeconds": 4. */
export function amounts(input) {
  // In [100,200] the comma separates two numbers. In 1,300 it does not.
  const out = [], text = input.replace(/[[(]\d+(?:\s*,\s*\d+)+[\])]/g, (x) => x.replaceAll(",", ";"));
  for (const m of text.matchAll(AMOUNT)) {
    let value = m[2] ? [m[2], ...m[3].split("*").slice(1)].map((x) => decimal(x.trim().replace(/n$/, ""))).reduce((a, b) => a && b && mul(a, b)) : int(/^an?$/i.test(m[4]) ? 1 : wordValue(m[4]));
    if (!value) continue;
    if (m[5]) value = mul(value, int(ten(SCALE[m[5].toLowerCase()])));
    const before = text.slice(Math.max(0, m.index - 80), m.index), after = text.slice(m.index + m[0].length, m.index + m[0].length + 60);
    const name = /([A-Za-z_$][\w$]*)["'`]?\s*(?:[:=]|=>|is|of|equals|(?:is )?set to|defaults to)\s*$/.exec(before)?.[1] ?? null;
    let unit = m[1] === "$" ? unitOf("usd") : m[1] === "€" ? unitOf("eur") : m[6] ? unitOf(m[6]) : null;
    if (!unit) {
      // A name can carry the unit of its value: ttl_ms, delaySeconds, fee_bps.
      const last = (name ?? "").replace(/([a-z\d])([A-Z])/g, "$1_$2").split("_").filter(Boolean).at(-1) ?? "";
      unit = last && name !== last ? unitOf(last) : null;
      if (!unit) { const note = /^[^\S\n]*[,;]?[^\S\n]*(?:\/\/|#|--|\/\*)[^\S\n]*(?:in )?([A-Za-zµ%]+)/.exec(after); if (note) unit = unitOf(note[1]); }
    }
    out.push({ value, unit: unit?.[0] ?? null, dim: unit?.[2] ?? null, sizes: unit?.[3] ?? [1n], name, word: !m[2], article: /^an?$/i.test(m[4] ?? ""), scaled: m[5] !== undefined, digits: m[2] ? (m[2].split(".")[1] ?? "").replace(/\D/g, "").length : 0, scale: m[5] ? SCALE[m[5].toLowerCase()] : 0, at: m.index, end: m.index + m[0].length, before, after });
  }
  return out;
}
/** "per day", "a year", "daily", "/s": the time that a rate belongs to. */
const PERIOD = [["second", /^(?:second|sec|s)$/], ["minute", /^(?:minute|min)$/], ["hour", /^(?:hour|hr|h|hourly)$/], ["day", /^(?:day|d|daily)$/], ["week", /^(?:week|weekly)$/], ["month", /^(?:month|monthly)$/], ["year", /^(?:year|yr|y|annum|annually|yearly|annual)$/], ["block", /^block$/], ["epoch", /^epoch$/]];
const periodOf = (q) => { const w = /^[^.;,\n]{0,24}?(?:\b(?:per|each|every|an?) |\/\s?|\b(?=(?:hourly|daily|weekly|monthly|yearly|annually)\b))([a-z]+)\b/i.exec(q.after)?.[1]?.toLowerCase(); return w ? PERIOD.find(([, re]) => re.test(w))?.[0] ?? null : null; };
const bases = (q) => q.sizes.map((s) => mul(q.value, int(s)));
const equal = (a, b) => a.dim === b.dim && bases(a).some((x) => bases(b).some((y) => same(x, y)));

/* --- texts that hold digits and are compared by their own rule ------------- */
export const ADDRESS = /\b0x[\da-f]{2,64}(?:(?:…|\.{2,3})[\da-f]{2,40})?/gi;
export const VERSION = /(?<![\w.])(?:v|version |release )(\d+(?:\.\d+)*)(?![\w]|\.\d)/gi;
/** A number with two or more dots is a version, with or without the word: 1.4.0. */
const BARE = /(?<![\w.])\d+\.\d+\.\d+(?:\.\d+)*(?![\w]|\.\d)/g, RANGE = /[\^~]\s?\d|[<>]=?\s?\d|\b\d+(?:\.\d+)*\.x\b|\b(?:or later|and later|or newer|or earlier|and earlier|and above|and below|through|range)\b/i;
export const CLOCK = /(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d(?:\.\d+)?)?\s?(UTC|GMT|Z|CET|CEST|BST|EST|EDT|PST|PDT|JST|SGT|IST|[+-]\d\d:?\d\d)?(?![\d:])/g;
const ZONE = { UTC: 0, GMT: 0, Z: 0, CET: 60, CEST: 120, BST: 60, EST: -300, EDT: -240, PST: -480, PDT: -420, JST: 540, SGT: 480, IST: 330 };
const clocks = (s) => [...s.matchAll(CLOCK)].map((m) => ({ minute: Number(m[1]) * 60 + Number(m[2]), offset: !m[3] ? null : m[3] in ZONE ? ZONE[m[3]] : (m[3][0] === "-" ? -1 : 1) * (Number(m[3].slice(1, 3)) * 60 + Number(m[3].slice(-2))) }));
export function clockCheck(claim, cited) {
  const have = clocks(cited);
  for (const c of clocks(claim)) {
    if (have.some((h) => h.minute === c.minute && (h.offset === c.offset || c.offset === null))) continue;
    if (c.offset !== null && have.some((h) => h.offset !== null && (h.minute - h.offset - c.minute + c.offset) % 1440 === 0)) return { question: "value_was_converted" };
    // The source names another zone, for example "Tokyo (UTC+9)".
    const zones = [...cited.matchAll(/\bUTC\s?([+-]\d{1,2})\b/g)].map((m) => Number(m[1]) * 60);
    if (c.offset === null && have.some((h) => h.offset !== null && zones.some((z) => (h.minute - h.offset + z - c.minute) % 1440 === 0))) return { question: "value_was_converted" };
    if (have.some((h) => h.minute === c.minute && h.offset === null)) return { question: "time_zone_not_in_evidence" };
    return { reason: "time_of_day_differs" };
  }
  return null;
}

const trim = (v) => v.replace(/(?:\.0+)+$/, "");
/** Names such as v3Router and swap_v2 carry a version too. */
const IN_NAME = /(?:(?<![A-Za-z\d])v|(?<=[a-z\d])V)(\d+)(?=[A-Z_])|_v(\d+)\b/g;
export const versions = (s) => [...s.matchAll(VERSION)].map((m) => trim(m[1])).concat([...s.matchAll(IN_NAME)].map((m) => m[1] ?? m[2]));
/** v1.4 and v1.4.0 are one version. A longer number in the claim says more than the evidence. A shorter one leaves something out. */
export function versionCheck(claim, quote, cited) {
  const inQuote = versions(quote), known = inQuote.length ? inQuote : versions(cited), said = versions(claim);
  let question = null;
  // A version that the source does not name can still lie in a range that it gives. Whether it does is for the reader.
  for (const [v] of claim.replace(VERSION, " ").matchAll(BARE)) {
    if (new RegExp(`(?<![\\d.])${trim(v).replaceAll(".", "\\.")}(?:\\.0)*(?!\\d|\\.\\d)`).test(cited)) continue;
    const line = v.split(".").slice(0, 2).join("\\.");
    if (!RANGE.test(cited) && !new RegExp(`(?<![\\d.])${line}(?![\\d.])`).test(cited)) return { reason: "other_version" };
    question = "version_needs_a_reader";
  }
  // A claim that compares two versions takes them from the whole passage.
  const both = new Set(said).size > 1 ? versions(cited) : [];
  for (const v of said) {
    if (known.includes(v) || both.includes(v)) continue;
    // "1.4.0" can stand in the source without the word version.
    if (!inQuote.length && new RegExp(`(?<![\\d.])${v.replaceAll(".", "\\.")}(?:\\.0)*(?![\\d]|\\.\\d)`).test(cited) && v.includes(".")) { question = "version_needs_a_reader"; continue; }
    if (known.some((k) => k.startsWith(`${v}.`))) { question = "version_shortened"; continue; }
    return { reason: "other_version" };
  }
  if (!said.length && inQuote.length) question = "version_left_out";
  return question && { question };
}

/* --- where a number of the claim can come from ------------------------------ */
const ABOUT = /(?:\b(?:about|around|roughly|approximately|approx\.?|circa|some|close to|near|just)|~|≈)\s*$/i, OVER = /\b(?:over|more than|above|just over|upwards of)\s*$/i, UNDER = /\b(?:nearly|almost|under|just under|less than|below)\s*$/i;
const CUE = {
  difference: /\b(?:by|difference|differs?|apart|gap|longer|shorter|more|less|fewer|higher|lower|larger|smaller|later|earlier|after|before|between|remain\w*|left|headroom|margin|spread|extra|additional|lasts?|lasted|long|runs?|ran|took|takes)\b/i,
  sum: /\b(?:total\w*|together|combined|sum|altogether|in all|overall|adds? up|both|up to|cumulative\w*|at most|worst case|maximum)\b/i,
  ratio: /\b(?:times|half|third|quarter|twice|double[sd]?|triple[sd]?|fold|ratio|percent|share|portion|of the|%|per|each|every)\b|%/i,
};
const FACTOR = { half: [1, 2], halved: [1, 2], halves: [1, 2], double: [2, 1], doubles: [2, 1], doubled: [2, 1], twice: [2, 1], triple: [3, 1], tripled: [3, 1], triples: [3, 1], thrice: [3, 1] };
const DAY = 86400000000n, TABLE = /(?:\bin|\$|\busd|\beur) ?(thousands|millions|billions)\b/i;

function origin(q, quoted, cited, text, days) {
  const known = cited.filter((k) => !k.article);
  const body = text.cited, equalDigits = known.filter((k) => same(k.value, q.value));
  if (equalDigits.length) {
    const mine = periodOf(q), theirs = equalDigits.map(periodOf);
    if (mine && theirs.every((p) => p && p !== mine)) return { reason: "unit_differs" };
    if (q.dim && equalDigits.every((k) => !k.dim)) {
      // The source says in words what its bare numbers mean.
      const note = /\b(?:measured|denominated|expressed|given|counted|specified|stored|values?|amounts?|(?:is|are)) in ([a-zµ]+)\b/i.exec(body)?.[1], unit = note && unitOf(note);
      if (unit && unit[2] !== q.dim) return { reason: "unit_differs" };
      if (!q.scaled && (TABLE.test(body) || (/^(?:usd|eth|tokens)$/.test(q.unit) && /\bdecimals?\b/i.test(body) && /\b(?:base|smallest|raw|minor) units?\b/i.test(body)))) return { reason: "scale_not_applied" };
    }
  }
  if (known.some((k) => same(k.value, q.value) && (k.unit === q.unit || (q.unit === null && !q.scaled)))) return { ok: true };
  if (q.dim && known.some((k) => k.dim && equal(k, q))) return { question: "value_was_converted" };
  if (known.some((k) => same(k.value, q.value))) {
    // The same digits. With another unit in the source they mean something else.
    const near = known.filter((k) => same(k.value, q.value));
    if (q.dim && near.every((k) => k.dim)) return { reason: "unit_differs" };
    return q.dim ? { question: "unit_not_in_evidence" } : { ok: true };
  }
  if (q.dim === "ratio" && known.some((k) => !k.dim && cmp(k.value, int(1)) <= 0 && bases(q).some((b) => same(b, mul(k.value, int(10000)))))) return { question: "value_was_converted" };
  // A bare number, and the unit in a comment of the same passage: "// seconds".
  if (q.dim === "time" && known.some((k) => !k.dim && [...body.matchAll(/\b(milliseconds|seconds|minutes|hours|days)\b/gi)].some((m) => bases(q).some((b) => same(b, mul(k.value, int(unitOf(m[1])[3][0]))))))) return { question: "value_was_converted" };
  if (q.dim === "time") {
    const c = clocks(body), about = ABOUT.test(q.before) || /\babout\b/i.test(q.before.slice(-20));
    if (c.some((a) => c.some((b) => a !== b && a.offset === b.offset && bases(q).some((x) => same(x, int(BigInt((a.minute - b.minute + 1440) % 1440) * 60000000n)))))) return { question: "value_was_calculated" };
    for (const n of known) for (const t of known) if (["blocks", "slots", "epochs"].includes(n.dim) && t.dim === "time" && /\b(?:per|a|each|every)\b/i.test(t.after.slice(0, 12)) && bases(q).some((x) => { const y = mul(n.value, bases(t)[0]); return same(x, y) || (about && cmp(mul(abs(sub(x, y)), int(20)), y) <= 0); })) return { question: "value_was_calculated" };
  }
  // Amounts in the smallest unit of a token, when the source says how many decimals it has.
  for (const m of body.matchAll(/\bdecimals?\b\W{0,12}(\d{1,2})\b|\b(\d{1,2})[- ]decimals?\b|\b(?:1e|10\s?(?:\*\*|\^)\s?)(\d{1,2})\b/gi)) {
    const f = int(ten(m[1] ?? m[2] ?? m[3]));
    if (known.some((k) => !k.dim && same(div(k.value, f), q.value))) return { question: "value_was_converted" };
  }
  const table = TABLE.exec(body)?.[1];
  if (table && known.some((k) => same(mul(k.value, int(ten(SCALE[table.slice(0, -1).toLowerCase()]))), q.value))) return { question: "value_was_converted" };

  // A rounded number has to say so, or to carry a word such as "million", and then it has to round correctly.
  const pairs = known.filter((k) => k.dim === q.dim).flatMap((k) => bases(k).flatMap((b) => bases(q).map((a) => [a, b])));
  const about = ABOUT.test(q.before), over = OVER.test(q.before), under = UNDER.test(q.before);
  if ((about || over || under) && pairs.some(([a, b]) => cmp(mul(abs(sub(a, b)), int(20)), b) <= 0 && (!over || cmp(b, a) > 0) && (!under || cmp(b, a) < 0))) return { question: "value_was_rounded" };
  if (q.scaled || q.digits > 0 || q.dim) {
    const step = q.scaled ? frac(ten(q.scale), ten(q.digits)) : frac(1n, ten(q.digits));
    if ((q.scaled || q.digits > 0) && pairs.some(([a, b]) => cmp(mul(abs(sub(a, b)), int(2)), mul(step, int(q.sizes[0]))) <= 0 && !same(a, b))) return { question: "value_was_rounded" };
  }
  // One step of arithmetic on numbers of the quote, when the claim says that it is one.
  for (const list of known.length <= 8 && quoted.length ? [quoted, known] : [quoted.length ? quoted : known]) if (calculated(q, list.slice(0, 10), text)) return { question: "value_was_calculated" };
  if (q.dim === "time" && days.length > 1 && days.some((a) => days.some((b) => a > b && bases(q).some((w) => same(w, int(BigInt(a - b) * DAY)))))) return { question: "value_was_calculated" };
  return null;
}
function calculated(q, src, text) {
  const want = bases(q), hit = (x) => x !== null && want.some((w) => same(w, x));
  for (const [i, a] of src.entries()) for (const [j, b] of src.entries()) {
    if (i === j) continue;
    const alike = a.dim === b.dim, a0 = bases(a)[0], b0 = bases(b)[0], fits = alike && (a.dim === q.dim || (!q.dim && !q.word));
    // 40% to 50% is ten percentage points. As a percentage of the start it is 25.
    const points = q.dim !== "ratio" || q.unit === "bps" || /\b(?:points?|pp|ppts?)\b/i.test(text.claim);
    if (fits && ((points && CUE.difference.test(text.claim) && hit(sub(a0, b0))) || (CUE.sum.test(text.claim) && i < j && hit(add(a0, b0))))) return true;
    if (!CUE.ratio.test(text.claim) && !CUE.sum.test(text.claim) && !(q.dim === "ratio" && CUE.difference.test(text.claim))) continue;
    if (alike && !q.dim && div(a0, b0) && same(div(a0, b0), q.value)) return true;
    if (alike && q.dim === "ratio" && b0.n !== 0n && (hit(mul(div(a0, b0), int(10000))) || hit(mul(abs(div(sub(a0, b0), b0)), int(10000))))) return true;
    if (i < j && (!a.dim || !b.dim) && (a.dim ?? b.dim) === q.dim && hit(mul(a0, b0))) return true;
  }
  if (src.length > 2 && CUE.sum.test(text.claim) && src.every((k) => k.dim === src[0].dim) && src[0].dim === q.dim && hit(src.map((k) => bases(k)[0]).reduce(add))) return true;
  return false;
}
/** The longest list in the text: [a, b, c], "a, b and c", or lines with bullets. */
function listSizes(s) {
  const out = new Set();
  for (const m of s.matchAll(/[[({]([^\][(){}]{3,400})[\])}]/g)) out.add(m[1].split(",").filter((x) => x.trim()).length);
  for (const m of s.matchAll(/((?:[^\s,.;:]+(?: [^\s,.;:]+){0,4}, ){1,12})(?:and |or )?[^\s,.;:]+/g)) out.add(m[1].split(", ").length);
  for (const m of s.matchAll(/((?:[^\s,.;:]+(?: [^\s,.;:]+){0,4}, )*)[^\s,.;:]+ (?:and|or) [^\s,.;:]+/g)) out.add(m[1].split(", ").length + 1);
  for (const m of s.matchAll(/:([^:.\n]*;[^:.\n]*)/g)) out.add(m[1].split(";").filter((x) => x.trim()).length);
  const bullets = s.match(/^\s*(?:[-*]|\d+[.)]) /gm)?.length ?? 0;
  if (bullets) out.add(bullets);
  return out;
}

/** "Of the two wstETH markets": two lines of the source name wstETH. */
function namedLines(q, cited) {
  const lines = cited.split(/\n|; /);
  return (q.after.match(/[\p{L}\p{N}_-]{4,}/gu) ?? []).slice(0, 2).some((w) => lines.filter((l) => new RegExp(`(?<![\\w])${w.replace(/s$/, "")}`, "i").test(l)).length === Number(q.value.n));
}
/**
 * Rows such as "rETH market: borrow cap 2,500". The claim names one row, and the number stands only in another one.
 * A row is named by the words that not every row has.
 */
function otherRow(claim, cited, q) {
  const rows = cited.split("\n").map((l) => /^[\s\-*|>"'`]*([A-Za-z_][\w ./()-]{0,40}?)["'`]?\s*(?:[:|]|=(?![=>]))\s*(.*)$/.exec(l)).filter(Boolean).map((m) => ({ words: m[1].match(/[\w.-]+/g) ?? [], amounts: amounts(`${m[1]}: ${m[2]}`) })).filter((r) => r.amounts.length);
  if (rows.length < 2) return false;
  const own = rows.map((r) => ({ ...r, words: r.words.filter((w) => w.length > 1 && !rows.every((x) => x.words.includes(w))) })).filter((r) => r.words.length);
  const named = (r) => r.words.every((w) => new RegExp(`(?<![\\w])${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w])`).test(claim)), has = (r) => r.amounts.some((k) => equal(k, q) || (same(k.value, q.value) && (!k.dim || !q.dim)));
  const with_number = own.filter(has);
  return with_number.length > 0 && !with_number.some(named) && own.some((r) => named(r) && !has(r) && r.amounts.some((k) => k.dim === q.dim));
}

/* --- limits ------------------------------------------------------------------ */
const LEAST = /\b(?:at least|minimum|min|no less than|not less than|no fewer than|or more|or higher|or later|and up|floor|lower bound|starts at)\b|>=|≥/i, MOST = /\b(?:at most|maximum|max|no more than|not more than|up to|cannot exceed|never exceeds?|or less|or fewer|(?:not|n't)(?: \w+){1,5} above|cap(?:s|ped)?|ceiling|upper bound|limit(?:s|ed)? to)\b|<=|≤|(?:^|[_a-z])max(?:[_A-Z]|$)/i;
const DEFAULT = /\bdefaults?\b|default/i, TURNED = /\b(?:not|never|no|fail\w*|revert\w*|reject\w*|refus\w*|block\w*|liquidat\w*|den(?:y|ies|ied)|disallow\w*|forbid\w*|below|above|under|over|exceed\w*|less|more|unless|until|throws?|errors?|stops?|paus\w*|skip\w*|ignor\w*)\b|[<>]/i;
const SINCE = /\b(?:since|from|starting at|as of|after)(?: (?:block|epoch|slot))?\s*#?\s*$/i, UNTIL = /\b(?:until|till|up to|through|ending at)(?: (?:block|epoch|slot))?\s*#?\s*$/i;
/** The words next to an amount, inside its own statement. */
const around = (s, q) => `${s.slice(Math.max(0, q.at - 45), q.at).split(/[.;\n](?:\s|$)/).at(-1)} # ${s.slice(q.end, q.end + 25).split(/[.;,\n]/)[0]}`;
function boundCheck(claim, cited, q, known) {
  const mine = around(claim, q), theirs = known.filter((k) => equal(k, q) || (same(k.value, q.value) && (!k.dim || !q.dim))).map((k) => around(cited, k));
  if (!theirs.length) return null;
  const lead = known.filter((k) => equal(k, q) || same(k.value, q.value)).map((k) => k.before);
  if ((SINCE.test(q.before) && lead.every((b) => UNTIL.test(b))) || (UNTIL.test(q.before) && lead.every((b) => SINCE.test(b)))) return { reason: "time_direction_differs" };
  const low = LEAST.test(mine), high = MOST.test(mine);
  if (low !== high && !TURNED.test(mine.replace(LEAST, " ").replace(MOST, " ")) && theirs.every((t) => (low ? MOST : LEAST).test(t) && !(low ? LEAST : MOST).test(t) && !TURNED.test(t.replace(LEAST, " ").replace(MOST, " ")))) return { reason: "bound_differs" };
  if ((low || high) && !DEFAULT.test(claim) && theirs.every((t) => DEFAULT.test(t) && !LEAST.test(t) && !MOST.test(t))) return { reason: "default_shown_as_limit" };
  if (DEFAULT.test(mine) && !DEFAULT.test(cited)) return { question: "default_not_in_evidence" };
  if ((low || high) && theirs.every((t) => !LEAST.test(t) && !MOST.test(t))) return { question: "limit_needs_a_reader" };
  return null;
}

/**
 * Compares every number of a claim with the evidence. mask(text) blanks what other rules compare, such as dates.
 * days: the days, as numbers, that the quote names.
 * Returns { reason } or { questions }.
 */
export function numberCheck(claim, quote, cited, { mask, days = [] }) {
  const clear = (s) => mask(s).replace(ADDRESS, (x) => " ".repeat(x.length)).replace(CLOCK, (x) => " ".repeat(x.length)).replace(VERSION, (x) => " ".repeat(x.length)).replace(BARE, (x) => " ".repeat(x.length));
  // "a minute and a half", "two and a half hours"
  const spoken = claim.replace(new RegExp(`\\b(an?|${WORD}) (hour|minute|day|week|month|year)s? and a half\\b`, "gi"), (_, n, u) => `${/^an?$/i.test(n) ? 1 : wordValue(n)}.5 ${u}s`).replace(new RegExp(`\\b(${WORD}) and a half\\b`, "gi"), (_, n) => `${wordValue(n)}.5`).replace(/\bhalf an hour\b/gi, "30 minutes");
  const said = clear(spoken), body = clear(cited), mine = amounts(said), known = amounts(body), quoted = amounts(clear(quote)).filter((x) => !x.article), questions = new Set(), text = { claim: said, cited };
  const literal = new Set((cited.match(/(?<![[(,\d])\d{1,3}(?:,\d{3})+(?:\.\d+)*(?![\d\]),])|\d+(?:\.\d+)*/g) ?? []).map((x) => x.replaceAll(",", "")));
  const spent = said.split("");
  for (const q of mine) {
    for (let i = q.at; i < q.end; i++) spent[i] = " ";
    const own = said.slice(q.at, q.end).trim();
    // "one" and "an hour" are often not counts. They are compared only when the quote gives an amount of the same kind.
    if ((q.article || /^one$/i.test(own)) && !(q.dim && quoted.some((k) => k.dim === q.dim))) continue;
    let r = origin(q, quoted, known, text, days);
    if (!r && q.word && !q.dim && new RegExp(`\\b${own}\\b`, "i").test(cited)) r = { ok: true };
    if (!r && !q.dim && !q.scaled && !q.word && literal.has(own.replaceAll(",", ""))) r = { ok: true };
    if (!r && !q.dim && q.value.d === 1n && q.value.n <= 20n && (listSizes(quote).has(Number(q.value.n)) || listSizes(cited).has(Number(q.value.n)) || (q.word && q.value.n > 1n && namedLines(q, cited)))) r = { question: "count_needs_a_reader" };
    if (!r) return { reason: q.dim && known.some((k) => same(k.value, q.value)) ? "unit_differs" : "unsupported_number" };
    if (r.reason) return r;
    if (r.question) questions.add(r.question);
    // The claim gives a value to a name. The source gives that name another one.
    const own_name = q.name && known.filter((k) => k.name === q.name);
    if (own_name?.length && !own_name.some((k) => origin(q, [k], [k], text, []))) return { reason: "source_shows_another_value" };
    if (otherRow(said, body, q)) return { reason: "number_belongs_to_another_row" };
    if (/\b(?:exactly|precisely)\s*[$€]?$/i.test(q.before)) { const like = known.filter((k) => equal(k, q) || same(k.value, q.value)); if (like.length && like.every((k) => ABOUT.test(k.before))) return { reason: "precision_overstated" }; }
    const b = boundCheck(said, body, q, known);
    if (b?.reason) return b;
    if (b) questions.add(b.question);
  }
  // Factors in words: "half", "twice". They need two numbers with that ratio, or the same word.
  const left = spent.join("");
  for (const [w] of left.matchAll(/\b(?:half|halve[sd]|doubled?|doubles|twice|tripled?|triples|thrice|dozens|hundreds|thousands|millions|billions|trillions?)\b/gi)) {
    if (new RegExp(`\\b${w}\\b`, "i").test(cited)) continue;
    const f = FACTOR[w.toLowerCase()], v = f && frac(BigInt(f[0]), BigInt(f[1]));
    const near = ABOUT.test(left.slice(0, left.search(new RegExp(`\\b${w}\\b`))));
    const is = (x) => same(x, v) || (near && cmp(mul(abs(sub(x, v)), int(20)), v) <= 0);
    if (!v || !known.slice(0, 12).some((a) => known.slice(0, 12).some((b) => a !== b && a.dim === b.dim && b.value.n !== 0n && a.value.n !== 0n && (is(div(bases(a)[0], bases(b)[0])) || is(div(bases(b)[0], bases(a)[0])))))) return { reason: "unsupported_number" };
    questions.add("value_was_calculated");
  }
  // Digits inside a name, such as ERC20.
  for (const [d] of left.matchAll(/\d+(?:\.\d+)*/g)) if (!literal.has(d)) return { reason: "unsupported_number" };
  return { questions: [...questions] };
}

/** Comparisons between two amounts of one claim, with their units: "500 ms is less than 1 s". */
export function orderCheck(claim) {
  const a = amounts(claim);
  for (let i = 0; i + 1 < a.length; i++) {
    const [x, y] = [a[i], a[i + 1]], gap = claim.slice(x.end, y.at);
    if (x.dim !== y.dim && x.dim && y.dim || gap.length > 60 || /[.;](?:\s|$)/.test(gap)) continue;
    const [p, q] = x.dim && y.dim ? [bases(x)[0], bases(y)[0]] : [x.value, y.value], c = cmp(p, q);
    const more = /\b(?:greater|higher|larger|more|bigger|longer|above)\b(?! than(?: \w+){2,} )/i.test(gap), less = /\b(?:less|lower|smaller|fewer|shorter|below)\b/i.test(gap), turned = /\b(?:not|never|no)\b|n't/i.test(gap);
    if (more !== less && !turned && (more ? c <= 0 : c >= 0) && /\b(?:is|are|was|were|than|above|below)\b/i.test(gap)) return { reason: "comparison_is_wrong" };
    const lead = claim.slice(Math.max(0, x.at - 70), x.at);
    if (!/\bfrom\s*\$?$/i.test(lead) || !/^\W*to\W*$/i.test(gap)) continue;
    const up = /\b(?:increase[sd]?|rose|raise[sd]?|grew|went up|climb(?:s|ed)|doubled)\b/i.test(lead), down = /\b(?:decrease[sd]?|fell|drop(?:s|ped)|reduce[sd]?|lower(?:s|ed)|went down|cuts?|halved)\b/i.test(lead);
    if (up !== down && (up ? c >= 0 : c <= 0)) return { reason: "comparison_is_wrong" };
  }
  return null;
}
