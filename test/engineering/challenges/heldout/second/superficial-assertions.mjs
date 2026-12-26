const js = String.raw;

const seatHead = js`// The seat list on a theatre group ticket, for example [4, 5, 6, 9] -> "4-6, 9".
//
// - Seats arrive in any order and may be named twice. The list is ascending by seat number, each seat once.
// - Three or more seats in a row are joined: "4-6". Two neighbours stay separate: "4, 5".
// - No seats at all is written "none".
// - The array of the caller is not changed: the seating plan uses its order afterwards.
`;

const vatHead = js`// Takes the value added tax out of a gross amount (the price on the shelf, tax included).
//
// - Amounts are whole cents, rates are whole percent from 0 to 100. Anything else is a RangeError.
// - tax = gross * rate / (100 + rate), rounded to the nearest cent. Half a cent is rounded away from zero.
// - net = gross - tax, so that both parts always add up to the gross amount.
// - A refund has a negative gross amount. It is the exact mirror image of the sale.
// - Every safe integer is a valid gross amount.
`;
const vatCheck = js`
function check(gross, rate) {
  if (!Number.isSafeInteger(gross)) throw new RangeError("gross must be whole cents");
  if (!Number.isInteger(rate) || rate < 0 || rate > 100) throw new RangeError("rate must be 0 to 100 percent");
}
`;

export default [
  {
    id: "seat-list-order",
    topic: "superficial-assertions",
    family: "typescript_javascript",
    title: "Group ticket prints seats 9, 10 and 11 as \"10, 11, 9\" instead of \"9-11\"",
    files: {
      "src/seat-list.mjs": seatHead + js`
export function seatList(seats) {
  if (seats.length === 0) return "none";
  const sorted = [...new Set(seats)].sort();
  const parts = [];
  let from = 0;
  for (let i = 1; i <= sorted.length; i += 1) {
    if (i < sorted.length && sorted[i] === sorted[i - 1] + 1) continue;
    const run = sorted.slice(from, i);
    if (run.length >= 3) parts.push(run[0] + "-" + run[run.length - 1]);
    else parts.push(...run);
    from = i;
  }
  return parts.join(", ");
}
`,
      "test/seat-list.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { seatList } from "../src/seat-list.mjs";

test("joins a row of seats", () => {
  assert.equal(seatList([1, 2, 3, 7]), "1-3, 7");
});
`,
    },
    request: {
      targets: ["src/seat-list.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { seatList } from "../src/seat-list.mjs";

test("seats 9 to 11 are one range", () => {
  assert.equal(seatList([9, 10, 11]), "9-11");
});
`,
      },
      cases: { reported_failure: "seats 9 to 11 are one range" },
      inputs: {},
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { seatList } from "../src/seat-list.mjs";

test("values worked out by hand", () => {
  assert.equal(seatList([]), "none");
  assert.equal(seatList([8]), "8");
  assert.equal(seatList([10, 9]), "9, 10");
  assert.equal(seatList([4, 5]), "4, 5");
  assert.equal(seatList([101, 9, 100, 99, 10]), "9, 10, 99-101");
  assert.equal(seatList([12, 11, 12, 10, 2, 2]), "2, 10-12");
});

test("the array of the caller keeps its order", () => {
  const seats = [30, 4, 5, 4, 100];
  seatList(seats);
  assert.deepEqual(seats, [30, 4, 5, 4, 100]);
  assert.equal(seatList(Object.freeze([11, 9, 10])), "9-11");
});

// Slow reference: walk over every seat number of the hall and look whether its neighbours are taken.
function reference(seats) {
  const taken = (n) => seats.includes(n);
  const parts = [];
  for (let n = 1; n <= 130; n += 1) {
    if (!taken(n)) continue;
    const inRow = (taken(n - 1) && taken(n + 1)) || (taken(n + 1) && taken(n + 2)) || (taken(n - 1) && taken(n - 2));
    if (!inRow) parts.push(String(n));
    else if (!taken(n - 1)) {
      let end = n;
      while (taken(end + 1)) end += 1;
      parts.push(n + "-" + end);
    }
  }
  return parts.join(", ") || "none";
}

test("agrees with a walk over the whole hall", () => {
  let x = 7;
  const next = () => (x = (x * 1103 + 12345) % 65536);
  for (let round = 0; round < 300; round += 1) {
    const seats = Array.from({ length: next() % 14 }, () => 90 + (next() >> 4) % 24);
    if (round % 3 === 0) seats.push(1 + round % 12);
    assert.equal(seatList([...seats]), reference(seats), JSON.stringify(seats));
  }
});
`,
    candidates: [
      {
        name: "numeric-compare",
        correct: true,
        why: "Compares seats as numbers in the copy; everything else stays the same.",
        files: {
          "src/seat-list.mjs": seatHead + js`
export function seatList(seats) {
  if (seats.length === 0) return "none";
  const sorted = [...new Set(seats)].sort((a, b) => a - b);
  const parts = [];
  let from = 0;
  for (let i = 1; i <= sorted.length; i += 1) {
    if (i < sorted.length && sorted[i] === sorted[i - 1] + 1) continue;
    const run = sorted.slice(from, i);
    if (run.length >= 3) parts.push(run[0] + "-" + run[run.length - 1]);
    else parts.push(...run);
    from = i;
  }
  return parts.join(", ");
}
`,
        },
      },
      {
        name: "collect-runs",
        correct: true,
        why: "Rewritten: builds runs first and formats them afterwards, with the pair rule and without touching the input.",
        files: {
          "src/seat-list.mjs": seatHead + js`
function runsOf(seats) {
  const runs = [];
  for (const seat of [...seats].sort((a, b) => a - b)) {
    const run = runs.at(-1);
    if (run && seat === run.last) continue;
    if (run && seat === run.last + 1) run.last = seat;
    else runs.push({ first: seat, last: seat });
  }
  return runs;
}

function runText({ first, last }) {
  if (first === last) return String(first);
  return first + (last - first === 1 ? ", " : "-") + last;
}

export function seatList(seats) {
  return runsOf(seats).map(runText).join(", ") || "none";
}
`,
        },
      },
      {
        name: "sorts-the-callers-array",
        correct: false,
        why: "Sorts the array of the caller in place; the header says that it is not changed.",
        files: {
          "src/seat-list.mjs": seatHead + js`
export function seatList(seats) {
  if (seats.length === 0) return "none";
  const sorted = [...new Set(seats.sort((a, b) => a - b))];
  const parts = [];
  let from = 0;
  for (let i = 1; i <= sorted.length; i += 1) {
    if (i < sorted.length && sorted[i] === sorted[i - 1] + 1) continue;
    const run = sorted.slice(from, i);
    if (run.length >= 3) parts.push(run[0] + "-" + run[run.length - 1]);
    else parts.push(...run);
    from = i;
  }
  return parts.join(", ");
}
`,
        },
      },
      {
        name: "joins-pairs-too",
        correct: false,
        why: "Writes two neighbours as \"4-5\"; the header says that a pair stays separate.",
        files: {
          "src/seat-list.mjs": seatHead + js`
export function seatList(seats) {
  const sorted = [...new Set(seats)].sort((a, b) => a - b);
  const runs = [];
  for (const seat of sorted) {
    const run = runs.at(-1);
    if (run && run[1] + 1 === seat) run[1] = seat;
    else runs.push([seat, seat]);
  }
  return runs.map(([a, b]) => (a === b ? String(a) : a + "-" + b)).join(", ") || "none";
}
`,
        },
      },
    ],
  },
  {
    id: "vat-out-of-gross",
    topic: "superficial-assertions",
    family: "financial_calculation",
    title: "Receipt shows 22.61 tax in a gross amount of 119.00 at 19 percent, 19.00 is right",
    files: {
      "src/vat.mjs": vatHead + vatCheck + js`
export function splitGross(gross, rate) {
  check(gross, rate);
  const tax = Math.round((gross * rate) / 100);
  return { net: gross - tax, tax };
}
`,
      "test/vat.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { splitGross } from "../src/vat.mjs";

test("without tax everything is net", () => {
  assert.deepEqual(splitGross(500, 0), { net: 500, tax: 0 });
});
`,
    },
    request: {
      targets: ["src/vat.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { splitGross } from "../src/vat.mjs";

test("tax is taken out of the gross amount", () => {
  assert.deepEqual(splitGross(11900, 19), { net: 10000, tax: 1900 });
  assert.deepEqual(splitGross(1070, 7), { net: 1000, tax: 70 });
});

test("net and tax add up", () => {
  for (const gross of [1, 99, 1234, 99999]) {
    const { net, tax } = splitGross(gross, 19);
    assert.equal(net + tax, gross);
  }
});

test("zero is fine and half cents are refused", () => {
  assert.deepEqual(splitGross(0, 19), { net: 0, tax: 0 });
  assert.throws(() => splitGross(10.5, 19), RangeError);
  assert.throws(() => splitGross(100, 101), RangeError);
});
`,
      },
      cases: {
        reference_values: "tax is taken out of the gross amount",
        parts_add_up: "net and tax add up",
        limits: "zero is fine and half cents are refused",
      },
      inputs: {
        rule: "tax = gross * rate / (100 + rate), to the nearest cent, half a cent away from zero; net = gross - tax",
        unit: "cent",
      },
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { splitGross } from "../src/vat.mjs";

const taxOf = (gross, rate) => splitGross(gross, rate).tax + 0; // + 0 turns -0 into 0

test("values worked out by hand", () => {
  assert.equal(taxOf(11900, 19), 1900);
  assert.equal(taxOf(100, 19), 16);  // 1900 / 119 = 15.97
  assert.equal(taxOf(3, 20), 1);     // 60 / 120 = exactly one half
  assert.equal(taxOf(2, 20), 0);     // 40 / 120 = one third
  assert.equal(taxOf(9, 20), 2);     // 180 / 120 = exactly one and a half
  assert.equal(taxOf(-3, 20), -1);
  assert.equal(taxOf(-100, 19), -16);
  assert.equal(taxOf(1, 100), 1);
  assert.equal(taxOf(700, 0), 0);
});

// Not the formula again: the rounded value must be the closest one, and at the same distance the one farther from zero.
function assertNearest(gross, rate) {
  const { net, tax } = splitGross(gross, rate);
  assert.ok(Number.isSafeInteger(net) && Number.isSafeInteger(tax));
  assert.equal(BigInt(net) + BigInt(tax), BigInt(gross));
  const whole = BigInt(100 + rate);
  const size = (n) => (n < 0n ? -n : n);
  const twice = 2n * (size(BigInt(tax)) * whole - size(BigInt(gross)) * BigInt(rate));
  assert.ok(twice > -whole && twice <= whole, gross + " at " + rate + " gives " + tax);
  assert.ok(tax === 0 || Math.sign(tax) === Math.sign(gross));
}

test("the tax is the nearest cent for sales and refunds", () => {
  for (const rate of [0, 1, 5, 7, 19, 20, 21, 50, 98, 100]) {
    for (let gross = -400; gross <= 400; gross += 1) assertNearest(gross, rate);
  }
});

test("very large amounts are exact", () => {
  for (const gross of [Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER - 5, -Number.MAX_SAFE_INTEGER]) {
    for (const rate of [7, 19, 20, 100]) assertNearest(gross, rate);
  }
});

test("other input is refused", () => {
  for (const [gross, rate] of [[1.5, 19], [NaN, 19], ["100", 19], [2 ** 53, 19], [100, -1], [100, 7.5], [100, 101]]) {
    assert.throws(() => splitGross(gross, rate), RangeError);
  }
});
`,
    candidates: [
      {
        name: "bigint-on-the-size",
        correct: true,
        why: "Rounds the absolute amount half up with whole numbers and puts the sign back.",
        files: {
          "src/vat.mjs": vatHead + vatCheck + js`
export function splitGross(gross, rate) {
  check(gross, rate);
  const size = BigInt(Math.abs(gross));
  const whole = BigInt(100 + rate);
  const rounded = Number((2n * size * BigInt(rate) + whole) / (2n * whole));
  const tax = gross < 0 && rounded > 0 ? -rounded : rounded;
  return { net: gross - tax, tax };
}
`,
        },
      },
      {
        name: "quotient-and-remainder",
        correct: true,
        why: "Divides and looks at the remainder; the step of one cent goes away from zero.",
        files: {
          "src/vat.mjs": vatHead + vatCheck + js`
function divideNearest(value, by) {
  const quotient = value / by;
  const rest = value % by;
  if (rest * 2n >= by) return quotient + 1n;
  if (rest * -2n >= by) return quotient - 1n;
  return quotient;
}

export function splitGross(gross, rate) {
  check(gross, rate);
  const tax = divideNearest(BigInt(gross) * BigInt(rate), BigInt(100 + rate));
  return { net: Number(BigInt(gross) - tax), tax: Number(tax) };
}
`,
        },
      },
      {
        name: "cuts-the-fraction",
        correct: false,
        why: "Cuts the fraction of a cent off; the header asks for the nearest cent.",
        files: {
          "src/vat.mjs": vatHead + vatCheck + js`
export function splitGross(gross, rate) {
  check(gross, rate);
  const tax = Number((BigInt(gross) * BigInt(rate)) / BigInt(100 + rate));
  return { net: gross - tax, tax };
}
`,
        },
      },
      {
        name: "refund-is-not-the-mirror",
        correct: false,
        why: "Adds a half also to negative amounts, so a refund of 1.00 at 19 percent returns 0.15 tax and not the 0.16 of the sale.",
        files: {
          "src/vat.mjs": vatHead + vatCheck + js`
export function splitGross(gross, rate) {
  check(gross, rate);
  const whole = BigInt(100 + rate);
  const tax = Number((2n * BigInt(gross) * BigInt(rate) + whole) / (2n * whole));
  return { net: gross - tax, tax };
}
`,
        },
      },
    ],
  },
];
