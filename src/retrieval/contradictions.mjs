// Points at passages that may contradict each other. It compares wording only and decides nothing: a hint is no
// evidence, and the absence of a hint does not mean that two passages agree.
import { words } from "./rank.mjs";

const NOT = new Set(["not", "never", "no", "cannot", "without"]), NUMBER = /(?<![\p{L}\p{N}_.-])\d[\d,]*(?:\.\d+)?(?:\s?%|\p{L}{1,5})?(?![\p{L}\p{N}_-])/gu;
const sentences = (text) => text.split(/(?<=[.!?])\s+|\n+/).filter((s) => s.trim()).slice(0, 200);
function features(text) {
  return sentences(text.replace(/n['\u2019]t\b/gi, " not")).map((s) => {
    const numbers = (s.match(NUMBER) ?? []).map((n) => n.replace(/[,\s]/g, "")), raw = s.toLowerCase().match(/[\p{L}]+/gu) ?? [];
    return { numbers, negated: raw.some((w) => NOT.has(w)), bag: new Set(words(s.replace(NUMBER, " ")).filter((w) => !NOT.has(w))) };
  }).filter((x) => x.bag.size >= 4);
}
const overlap = (a, b) => { let n = 0; for (const w of a) if (b.has(w)) n++; return n / (a.size + b.size - n); };

/**
 * passages: [{ id, text }]. Two sentences about the same thing with other numbers, or with and without a negation.
 * Returns [{ ids, kind }], at most one entry for each pair and kind.
 */
export function possibleConflicts(passages, { similarity = 0.7 } = {}) {
  const all = passages.map((p) => ({ id: p.id, s: features(p.text) })), out = [];
  for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) {
    const kinds = new Set();
    for (const a of all[i].s) for (const b of all[j].s) {
      if (overlap(a.bag, b.bag) < similarity) continue;
      if (a.negated !== b.negated) kinds.add("negation");
      else if (a.numbers.length && b.numbers.length && a.numbers.join(" ") !== b.numbers.join(" ")) kinds.add("number");
    }
    for (const kind of [...kinds].sort()) out.push({ ids: [all[i].id, all[j].id].sort(), kind });
  }
  return out;
}
