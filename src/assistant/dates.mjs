// Dates of a text, and the event that each one belongs to (#13).
/** A chain ID that names its chain. The chain rule compares it, so "chain 8453" can stand for Base. */
const CHAIN_ID = /\bchain[_ ]?(?:id)?\b\W{0,4}(?:1|10|137|8453|42161|43114)\b(?![.,]?\d)/gi;
const MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];
const MONTH = MONTHS.map((m) => (m === "may" ? "May" : `[${m[0].toUpperCase()}${m[0]}]${m.slice(1, 3)}(?:${m.slice(3)})?`)).join("|");
const DATE = new RegExp(`\\b(\\d{4})-(\\d\\d)(?:-(\\d\\d))?(?!\\d)(?:T(?=\\d))?|\\b(?:(\\d{1,2})(?:st|nd|rd|th)?(?: of)? )?(${MONTH})\\.?(?: (\\d{1,2})(?:st|nd|rd|th)?(?!\\d),?)?(?: (\\d{4})\\b)?`, "g");
/** Dates as 2026-03-01, 2026-03 or, without a year, --03-01. A month alone, such as "May", is no date. */
export const dates = (s) => [...s.matchAll(DATE)].map((m) => {
  const day = m[4] ?? m[6], month = m[5] ? String(MONTHS.findIndex((x) => x.startsWith(m[5].slice(0, 3).toLowerCase())) + 1).padStart(2, "0") : m[2];
  return { key: m[1] ? `${m[1]}-${m[2]}${m[3] ? `-${m[3]}` : ""}` : `${m[7] ?? "-"}-${month}${day ? `-${day.padStart(2, "0")}` : ""}`, bare: Boolean(m[5]) && !day && !m[7], at: m.index, length: m[0].length, before: s.slice(Math.max(0, m.index - 24), m.index).toLowerCase(), clause: s.slice(Math.max(0, m.index - 60), m.index).split(/[.;,\n]\s|\b(?:and|but|then|while)\b/).at(-1) };
}).filter((d) => !d.bare);
export const sameDate = (a, b) => { const [x, y] = [a.key, b.key].map((k) => k.replace(/^--/, "")); return a.key.startsWith("--") || b.key.startsWith("--") ? x.endsWith(y) || y.endsWith(x) : x.startsWith(y) || y.startsWith(x); };
/** Blanks the digits that the rules for dates and chains compare. */
export const maskCompared = (s) => { const c = s.split(""); for (const d of dates(s)) for (let i = d.at; i < d.at + d.length; i++) c[i] = " "; return c.join("").replace(CHAIN_ID, (x) => " ".repeat(x.length)); };
export const days = (s) => [...new Set(dates(s).filter((d) => /^\d{4}-\d\d-\d\d$/.test(d.key)).map((d) => Date.parse(`${d.key}T00:00:00Z`) / 86400000))].filter(Number.isInteger);
/** Dates that the source gives in another form: Unix time, or a date and a number of days after it. */
export function derivedDates(s, spans) {
  const base = days(s), iso = (d) => new Date(d * 86400000).toISOString().slice(0, 10);
  const unix = [...s.matchAll(/(?<!\d)(1\d{9})(?!\d)/g)].map((m) => Math.floor(Number(m[1]) / 86400));
  const zone = /\bUTC\s?[+-]\d{1,2}\b/.test(s) ? base.flatMap((d) => [d - 1, d + 1]) : [];
  return [...unix, ...zone, ...base.flatMap((d) => spans.map((n) => d + n))].map((d) => ({ key: iso(d) }));
}
/** What happens on a date, from the last such word before it. Announcing a change is not making it. */
const ROLES = [["told", /\b(?:announce[sd]?|published?|proposed|posted|disclosed|reported|drafted|filed)\b/gi], ["decided", /\b(?:voted?|approved|passed|ratified|accepted|agreed|signed)\b/gi], ["starts", /\b(?:takes? effect|took effect|effective|enters? into force|activat\w+|enabled|dropped|changed|switched|became|starts?(?:_?(?:at|on|date|time))?|started|begins?|began|applies|applied|in force|opens?|opened)\b/gi], ["ends", /\b(?:expires?(?:_?(?:at|on|date|time))?|expired|expiry|ends?(?:_?(?:at|on|date|time))?|ended|closes?|closed|sunsets?|removed|retired|until|through)\b/gi]];
export const role = (d) => ROLES.flatMap(([n, re]) => [...d.clause.matchAll(re)].map((m) => ({ n, at: m.index }))).sort((a, b) => b.at - a.at)[0]?.n ?? null;
