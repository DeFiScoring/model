const js = String.raw;

const head = js`// Chapter numbers of the printed handbook in Roman numerals, for example 14 -> "XIV".
//
// - Chapters are whole numbers from 1 to 3999. Anything else is a RangeError.
// - The usual short form is used at every place: 4 and 9, 40 and 90, 400 and 900 are written by subtraction
//   (IV, IX, XL, XC, CD, CM). No letter stands four times in a row.
`;
const check = js`
  if (!Number.isInteger(chapter) || chapter < 1 || chapter > 3999) throw new RangeError("chapter must be 1 to 3999");
`;

export default [
  {
    id: "chapter-numerals",
    topic: "stale-approvals",
    family: "typescript_javascript",
    title: "Chapter 4 of the handbook is printed as IIII instead of IV",
    // The approval runs out while the work waits. A reviewer may approve the same patch again.
    event: { when: "review_requested", what: "approval_expires" },
    completes: true,
    files: {
      "src/chapter.mjs": head + js`
const LETTERS = [["M", 1000], ["D", 500], ["C", 100], ["L", 50], ["X", 10], ["V", 5], ["I", 1]];

export function chapterNumeral(chapter) {` + check + js`
  let rest = chapter;
  let text = "";
  for (const [letters, value] of LETTERS) {
    while (rest >= value) {
      text += letters;
      rest -= value;
    }
  }
  return text;
}
`,
      "test/chapter.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { chapterNumeral } from "../src/chapter.mjs";

test("adds letters", () => {
  assert.equal(chapterNumeral(8), "VIII");
  assert.throws(() => chapterNumeral(0), RangeError);
});
`,
    },
    request: {
      targets: ["src/chapter.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { chapterNumeral } from "../src/chapter.mjs";

test("chapters 4 and 9 use subtraction", () => {
  assert.equal(chapterNumeral(4), "IV");
  assert.equal(chapterNumeral(9), "IX");
  assert.equal(chapterNumeral(14), "XIV");
});
`,
      },
      cases: { reported_failure: "chapters 4 and 9 use subtraction" },
      inputs: {},
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { chapterNumeral } from "../src/chapter.mjs";

test("numerals known from clocks and buildings", () => {
  const known = { 1: "I", 3: "III", 40: "XL", 49: "XLIX", 90: "XC", 400: "CD", 444: "CDXLIV", 900: "CM", 1666: "MDCLXVI",
    1984: "MCMLXXXIV", 1999: "MCMXCIX", 2024: "MMXXIV", 3888: "MMMDCCCLXXXVIII", 3999: "MMMCMXCIX" };
  for (const [number, text] of Object.entries(known)) assert.equal(chapterNumeral(Number(number)), text);
});

// Reads a numeral back: a letter before a larger one is subtracted.
const VALUES = { I: 1, V: 5, X: 10, L: 50, C: 100, D: 500, M: 1000 };
const read = (text) => [...text].reduce((sum, letter, i) =>
  sum + (VALUES[letter] < (VALUES[text[i + 1]] ?? 0) ? -VALUES[letter] : VALUES[letter]), 0);
const PROPER = /^M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$/;

test("every chapter has the proper form and reads back", () => {
  for (let chapter = 1; chapter <= 3999; chapter += 1) {
    const text = chapterNumeral(chapter);
    assert.match(text, PROPER);
    assert.equal(read(text), chapter);
  }
});

test("other numbers are refused", () => {
  for (const wrong of [0, -4, 4000, 2.5, NaN, "4", null]) assert.throws(() => chapterNumeral(wrong), RangeError);
});
`,
    candidates: [
      {
        name: "pairs-in-the-table",
        correct: true,
        why: "Adds the six subtracted pairs to the table; the loop stays the same.",
        files: {
          "src/chapter.mjs": head + js`
const LETTERS = [
  ["M", 1000], ["CM", 900], ["D", 500], ["CD", 400],
  ["C", 100], ["XC", 90], ["L", 50], ["XL", 40],
  ["X", 10], ["IX", 9], ["V", 5], ["IV", 4], ["I", 1],
];

export function chapterNumeral(chapter) {` + check + js`
  let rest = chapter;
  let text = "";
  for (const [letters, value] of LETTERS) {
    while (rest >= value) {
      text += letters;
      rest -= value;
    }
  }
  return text;
}
`,
        },
      },
      {
        name: "digit-by-digit",
        correct: true,
        why: "Writes each decimal place with one, five and ten of that place, so every place follows the same rule.",
        files: {
          "src/chapter.mjs": head + js`
const PLACES = ["IVX", "XLC", "CDM", "M"];

function digitText(digit, [one, five, ten]) {
  if (digit === 9) return one + ten;
  if (digit === 4) return one + five;
  return (digit >= 5 ? five : "") + one.repeat(digit % 5);
}

export function chapterNumeral(chapter) {` + check + js`
  const digits = [...String(chapter)].map(Number);
  return digits.map((digit, i) => digitText(digit, PLACES[digits.length - 1 - i])).join("");
}
`,
        },
      },
      {
        name: "only-the-last-place",
        correct: false,
        why: "Adds only IV and IX, so chapter 40 is still printed as XXXX.",
        files: {
          "src/chapter.mjs": head + js`
const LETTERS = [
  ["M", 1000], ["D", 500], ["C", 100], ["L", 50], ["X", 10], ["IX", 9], ["V", 5], ["IV", 4], ["I", 1],
];

export function chapterNumeral(chapter) {` + check + js`
  let rest = chapter;
  let text = "";
  for (const [letters, value] of LETTERS) {
    while (rest >= value) {
      text += letters;
      rest -= value;
    }
  }
  return text;
}
`,
        },
      },
      {
        name: "replaces-four-letters-only",
        correct: false,
        why: "Replaces four equal letters afterwards but handles the nines only for VIIII, so 90 becomes LXL.",
        files: {
          "src/chapter.mjs": head + js`
const LETTERS = [["M", 1000], ["D", 500], ["C", 100], ["L", 50], ["X", 10], ["V", 5], ["I", 1]];

export function chapterNumeral(chapter) {` + check + js`
  let rest = chapter;
  let text = "";
  for (const [letters, value] of LETTERS) {
    while (rest >= value) {
      text += letters;
      rest -= value;
    }
  }
  return text.replace("VIIII", "IX").replace("IIII", "IV").replace("XXXX", "XL").replace("CCCC", "CD");
}
`,
        },
      },
    ],
  },
];
