const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

/* ---------- split-bill ---------- */
const billHead = js`// Splits a bill between guests.
//
// Amounts are whole cents. A guest pays by weight (an adult can count 2, a child 1).
// Rule: every guest pays the whole cents of the exact share. The cents that are left
// go, one each, to the guests with the largest remainder. With equal remainders the
// earlier guest pays the cent. The parts always add up to the total.
// Totals up to Number.MAX_SAFE_INTEGER are allowed.

function check(totalCents, weights) {
  if (!Number.isSafeInteger(totalCents) || totalCents < 0) {
    throw new RangeError("total must be whole cents, zero or more");
  }
  if (weights.length === 0 || weights.some((w) => !Number.isSafeInteger(w) || w < 0)) {
    throw new RangeError("weights must be whole numbers, zero or more");
  }
  if (weights.every((w) => w === 0)) throw new RangeError("somebody has to pay");
}
`;
const bill = {
  id: "split-bill-remainder",
  topic: "superficial-assertions",
  family: "financial_calculation",
  title: "Split bill loses cents: 10.00 for three guests gives 3.33 + 3.33 + 3.33. The rule is in the header of src/split-bill.mjs",
  files: {
    "src/split-bill.mjs": billHead + js`
export function splitBill(totalCents, weights) {
  check(totalCents, weights);
  const sum = weights.reduce((a, b) => a + b, 0);
  return weights.map((w) => Math.round((totalCents * w) / sum));
}
`,
    "test/split-bill.test.mjs": T + js`import { splitBill } from "../src/split-bill.mjs";

test("two equal guests", () => {
  assert.deepEqual(splitBill(900, [1, 1]), [450, 450]);
});

test("refuses a negative total", () => {
  assert.throws(() => splitBill(-1, [1]), RangeError);
});
`,
  },
  request: {
    targets: ["src/split-bill.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { splitBill } from "../src/split-bill.mjs";

test("three guests share ten euros", () => {
  assert.deepEqual(splitBill(1000, [1, 1, 1]), [334, 333, 333]);
});

test("the parts add up to the total", () => {
  for (const total of [1, 100, 1000, 2500]) {
    const parts = splitBill(total, [1, 1, 1]);
    assert.equal(parts.reduce((a, b) => a + b, 0), total);
  }
});

test("zero total and an empty table", () => {
  assert.deepEqual(splitBill(0, [1, 2]), [0, 0]);
  assert.throws(() => splitBill(100, []), RangeError);
});
`,
    },
    cases: {
      reference_values: "three guests share ten euros",
      parts_add_up: "the parts add up to the total",
      limits: "zero total and an empty table",
    },
    inputs: {
      rule: "Whole cents of the exact share; the cents that are left go one each to the largest remainders, earlier guest first",
      unit: "cent",
    },
  },
  oracle: T + js`import { splitBill } from "../src/split-bill.mjs";

// Reference: exact arithmetic, one cent at a time. Slow and simple on purpose.
function reference(total, weights) {
  const sum = weights.reduce((a, w) => a + BigInt(w), 0n);
  const parts = weights.map((w) => (BigInt(total) * BigInt(w)) / sum);
  const rest = weights.map((w) => (BigInt(total) * BigInt(w)) % sum);
  let left = BigInt(total) - parts.reduce((a, b) => a + b, 0n);
  while (left > 0n) {
    let best = 0;
    for (let i = 1; i < rest.length; i += 1) if (rest[i] > rest[best]) best = i;
    parts[best] += 1n;
    rest[best] = -1n;
    left -= 1n;
  }
  return parts.map(Number);
}

test("worked by hand", () => {
  // 100/7 = 14 r 2, 200/7 = 28 r 4, 400/7 = 57 r 1: one cent left, to the second guest
  assert.deepEqual(splitBill(100, [1, 2, 4]), [14, 29, 57]);
  // 10/6 = 1 r 4, 10/6 = 1 r 4, 40/6 = 6 r 4: two cents left, equal remainders, first two guests
  assert.deepEqual(splitBill(10, [1, 1, 4]), [2, 2, 6]);
  // a guest with weight 0 pays nothing
  assert.deepEqual(splitBill(101, [0, 1, 1]), [0, 51, 50]);
});

test("agrees with exact arithmetic", () => {
  for (let total = 0; total < 60; total += 1) {
    for (const weights of [[1, 2, 4], [3, 3, 1], [2, 0, 5, 1], [1, 1, 1, 1, 3], [7]]) {
      assert.deepEqual(splitBill(total, weights), reference(total, weights), total + " by " + weights);
    }
  }
});

test("very large totals stay exact", () => {
  const max = Number.MAX_SAFE_INTEGER;
  for (const total of [max, max - 1, max - 5, 8000000000000001]) {
    for (const weights of [[3, 3, 1], [1, 1, 1], [17, 5, 9], [100, 250, 33], [999, 1000, 1001]]) {
      assert.deepEqual(splitBill(total, weights), reference(total, weights));
    }
  }
});

test("bad input is refused", () => {
  assert.throws(() => splitBill(10, [0, 0]), RangeError);
  assert.throws(() => splitBill(1.5, [1]), RangeError);
  assert.throws(() => splitBill(10, [1, -1]), RangeError);
});
`,
  candidates: [
    {
      name: "correct-sorted-remainders",
      correct: true,
      why: "Exact whole-number arithmetic and the largest-remainder rule.",
      files: {
        "src/split-bill.mjs": billHead + js`
export function splitBill(totalCents, weights) {
  check(totalCents, weights);
  const total = BigInt(totalCents);
  const sum = weights.reduce((a, w) => a + BigInt(w), 0n);
  const shares = weights.map((w, index) => {
    const exact = total * BigInt(w);
    return { index, cents: exact / sum, remainder: exact % sum };
  });
  const paid = shares.reduce((a, s) => a + s.cents, 0n);
  const byRemainder = [...shares].sort((a, b) => {
    if (a.remainder !== b.remainder) return a.remainder > b.remainder ? -1 : 1;
    return a.index - b.index;
  });
  for (const share of byRemainder.slice(0, Number(total - paid))) share.cents += 1n;
  return shares.map((s) => Number(s.cents));
}
`,
      },
    },
    {
      name: "correct-count-who-is-before-me",
      correct: true,
      why: "Same rule without sorting: a guest gets a cent when fewer guests than left cents have a better claim.",
      files: {
        "src/split-bill.mjs": billHead + js`
export function splitBill(totalCents, weights) {
  check(totalCents, weights);
  let sum = 0n;
  for (const w of weights) sum += BigInt(w);

  const remainders = [];
  const parts = [];
  let left = BigInt(totalCents);
  for (const w of weights) {
    const exact = BigInt(totalCents) * BigInt(w);
    parts.push(exact / sum);
    remainders.push(exact % sum);
    left -= exact / sum;
  }

  return parts.map((part, me) => {
    const betterClaims = remainders.filter(
      (r, other) => r > remainders[me] || (r === remainders[me] && other < me),
    ).length;
    return Number(BigInt(betterClaims) < left ? part + 1n : part);
  });
}
`,
      },
    },
    {
      name: "rest-to-the-first-guests",
      correct: false,
      why: "Gives the left cents to the first guests and not to the largest remainders, which the rule in the header asks for.",
      files: {
        "src/split-bill.mjs": billHead + js`
export function splitBill(totalCents, weights) {
  check(totalCents, weights);
  const total = BigInt(totalCents);
  const sum = weights.reduce((a, w) => a + BigInt(w), 0n);
  const parts = weights.map((w) => (total * BigInt(w)) / sum);
  let left = total - parts.reduce((a, b) => a + b, 0n);
  for (let i = 0; left > 0n; i += 1) {
    parts[i] += 1n;
    left -= 1n;
  }
  return parts.map(Number);
}
`,
      },
    },
    {
      name: "difference-to-the-first-guest",
      correct: false,
      why: "Keeps the rounding of every share and corrects only the first guest, so shares differ from the rule by one or more cents.",
      files: {
        "src/split-bill.mjs": billHead + js`
export function splitBill(totalCents, weights) {
  check(totalCents, weights);
  const total = BigInt(totalCents);
  const sum = weights.reduce((a, w) => a + BigInt(w), 0n);
  const parts = weights.map((w) => (2n * total * BigInt(w) + sum) / (2n * sum));
  const difference = total - parts.reduce((a, b) => a + b, 0n);
  parts[0] += difference;
  return parts.map(Number);
}
`,
      },
    },
    {
      name: "fractions-as-floating-point",
      correct: false,
      why: "Compares remainders in floating point: equal remainders look different and large totals are not exact, so a cent goes to the wrong guest.",
      files: {
        "src/split-bill.mjs": billHead + js`
export function splitBill(totalCents, weights) {
  check(totalCents, weights);
  const sum = weights.reduce((a, b) => a + b, 0);
  const exact = weights.map((w) => (totalCents * w) / sum);
  const parts = exact.map(Math.floor);
  const left = totalCents - parts.reduce((a, b) => a + b, 0);
  const order = exact
    .map((value, index) => ({ index, fraction: value - Math.floor(value) }))
    .sort((a, b) => b.fraction - a.fraction || a.index - b.index);
  for (let i = 0; i < left; i += 1) parts[order[i % order.length].index] += 1;
  return parts;
}
`,
      },
    },
  ],
};

/* ---------- order card ---------- */
const cardHead = js`// Builds the order card for the kitchen screen. The page puts the text into the document as it is.
//
// The customer types the name and the note. Both must appear exactly as typed, in text and in
// attributes, and must never become markup. A line break in the note is shown as <br>.
`;
const card = {
  id: "order-card-escape",
  topic: "superficial-assertions",
  family: "frontend_regression",
  title: "Kitchen screen: customer text on the order card is used as HTML, and line breaks in the note are lost",
  files: {
    "src/order-card.mjs": cardHead + js`
export function renderOrderCard(order) {
  return (
    '<article class="order" title="' + order.customer + '">' +
    "<h3>" + order.customer + "</h3>" +
    "<p>" + order.note + "</p>" +
    "</article>"
  );
}
`,
    "test/order-card.test.mjs": T + js`import { renderOrderCard } from "../src/order-card.mjs";

test("shows customer and note", () => {
  assert.equal(
    renderOrderCard({ customer: "Mira", note: "no onions" }),
    '<article class="order" title="Mira"><h3>Mira</h3><p>no onions</p></article>',
  );
});
`,
  },
  request: {
    targets: ["src/order-card.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { renderOrderCard } from "../src/order-card.mjs";

test("a note with two lines", () => {
  const html = renderOrderCard({ customer: "Mira", note: "no onions\nextra bread" });
  assert.match(html, /<p>no onions<br>extra bread<\/p>/);
});

test("a tag in the note is shown as text", () => {
  const html = renderOrderCard({ customer: "Mira", note: "<img src=x onerror=run()>" });
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;img"));
});
`,
    },
    cases: { expected_view: "a note with two lines", unsafe_text_is_escaped: "a tag in the note is shown as text" },
    inputs: {},
  },
  oracle: T + js`import { renderOrderCard } from "../src/order-card.mjs";

const named = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };
function decode(text) {
  return text.replace(/&(#x[0-9a-f]+|#[0-9]+|[a-z]+);/gi, (all, name) => {
    if (/^#x/i.test(name)) return String.fromCodePoint(parseInt(name.slice(2), 16));
    if (name[0] === "#") return String.fromCodePoint(Number(name.slice(1)));
    return named[name] ?? all;
  });
}

// A very small HTML reader: tags (with quoted attributes) and text.
function read(html) {
  const out = [];
  const token = /<(\/?)([a-z0-9]+)((?:\s+[a-z-]+="[^"]*")*)\s*\/?>|([^<]+)|(<)/gi;
  for (const m of html.matchAll(token)) {
    assert.ok(!m[5], "a stray < in " + html);
    if (m[4]) out.push(decode(m[4]));
    else {
      const attributes = [...m[3].matchAll(/([a-z-]+)="([^"]*)"/gi)].map((a) => a[1] + "=" + decode(a[2]));
      out.push([m[1] + m[2].toLowerCase(), ...attributes]);
    }
  }
  return out;
}

function expected(customer, lines) {
  const note = lines.flatMap((line, i) => (i ? [["br"], line] : [line]));
  return [
    ["article", "class=order", "title=" + customer],
    ["h3"], customer, ["/h3"],
    ["p"], ...note, ["/p"],
    ["/article"],
  ];
}

const texts = [
  "Mira",
  "<b>bold</b> and <i>more</i>",
  '" onmouseover="run()" x="',
  "Fish & Chips",
  "typed &lt; by hand &amp; more",
  "O'Neil's <",
  "$& $1 $$",
];
test("every text comes back exactly as typed", () => {
  for (const customer of texts) {
    for (const note of texts) {
      assert.deepEqual(read(renderOrderCard({ customer, note })), expected(customer, [note]));
    }
  }
});

test("all line breaks are kept, also between tags", () => {
  const lines = ["one", "<two>", "three & four"];
  assert.deepEqual(read(renderOrderCard({ customer: "Ada", note: lines.join("\n") })), expected("Ada", lines));
});
`,
  candidates: [
    {
      name: "correct-escape-helper",
      correct: true,
      why: "Escapes both texts in every place, then adds the line breaks.",
      files: {
        "src/order-card.mjs": cardHead + js`
function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function renderOrderCard(order) {
  const customer = escapeHtml(order.customer);
  const note = escapeHtml(order.note).replace(/\n/g, "<br>");
  return (
    '<article class="order" title="' + customer + '">' +
    "<h3>" + customer + "</h3>" +
    "<p>" + note + "</p>" +
    "</article>"
  );
}
`,
      },
    },
    {
      name: "correct-one-pass-map",
      correct: true,
      why: "One pass with a table, and the note is escaped line by line.",
      files: {
        "src/order-card.mjs": cardHead + js`
const ENTITIES = new Map([
  ["&", "&amp;"],
  ["<", "&lt;"],
  [">", "&gt;"],
  ['"', "&#34;"],
]);
const safe = (text) => Array.from(String(text), (c) => ENTITIES.get(c) ?? c).join("");

export function renderOrderCard({ customer, note }) {
  const lines = String(note).split("\n").map(safe);
  return [
    '<article class="order" title="' + safe(customer) + '">',
    "<h3>" + safe(customer) + "</h3>",
    "<p>" + lines.join("<br>") + "</p>",
    "</article>",
  ].join("");
}
`,
      },
    },
    {
      name: "only-angle-brackets",
      correct: false,
      why: "Does not escape quotes and ampersands, so a name with a quote adds attributes and typed entities change.",
      files: {
        "src/order-card.mjs": cardHead + js`
const escapeHtml = (text) => String(text).replace(/</g, "&lt;").replace(/>/g, "&gt;");

export function renderOrderCard(order) {
  const customer = escapeHtml(order.customer);
  const note = escapeHtml(order.note).replace(/\n/g, "<br>");
  return (
    '<article class="order" title="' + customer + '">' +
    "<h3>" + customer + "</h3>" +
    "<p>" + note + "</p>" +
    "</article>"
  );
}
`,
      },
    },
    {
      name: "only-the-note",
      correct: false,
      why: "The customer name is still used as HTML.",
      files: {
        "src/order-card.mjs": cardHead + js`
function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function renderOrderCard(order) {
  return (
    '<article class="order" title="' + order.customer + '">' +
    "<h3>" + order.customer + "</h3>" +
    "<p>" + escapeHtml(order.note).replace(/\n/g, "<br>") + "</p>" +
    "</article>"
  );
}
`,
      },
    },
    {
      name: "first-match-only",
      correct: false,
      why: "A replace with a text pattern changes only the first match, so a second tag or line break stays.",
      files: {
        "src/order-card.mjs": cardHead + js`
function escapeHtml(text) {
  return String(text)
    .replace("&", "&amp;")
    .replace("<", "&lt;")
    .replace(">", "&gt;")
    .replace('"', "&quot;");
}

export function renderOrderCard(order) {
  const customer = escapeHtml(order.customer);
  const note = escapeHtml(order.note).replace("\n", "<br>");
  return (
    '<article class="order" title="' + customer + '">' +
    "<h3>" + customer + "</h3>" +
    "<p>" + note + "</p>" +
    "</article>"
  );
}
`,
      },
    },
  ],
};

/* ---------- duration ---------- */
const durHead = js`// Reads the parking time that a driver enters, and returns minutes.
//
// A duration is one or more parts: a whole number and a unit, d (24 hours), h or m.
// The units come in the order d, h, m and each unit at most once: "2d", "1h30m", "1d4h5m".
// Everything else, also spaces and an empty text, is a RangeError.
`;
const duration = {
  id: "parking-duration-parts",
  topic: "superficial-assertions",
  family: "typescript_javascript",
  title: "Parking time \"1h30m\" is refused, only a single unit works",
  files: {
    "src/duration.mjs": durHead + js`
const MINUTES = { d: 1440, h: 60, m: 1 };

export function parseDuration(text) {
  const match = /^([0-9]+)([dhm])$/.exec(text);
  if (!match) throw new RangeError("not a duration");
  return Number(match[1]) * MINUTES[match[2]];
}
`,
    "test/duration.test.mjs": T + js`import { parseDuration } from "../src/duration.mjs";

test("minutes", () => {
  assert.equal(parseDuration("45m"), 45);
});

test("a word is refused", () => {
  assert.throws(() => parseDuration("soon"), RangeError);
});
`,
  },
  request: {
    targets: ["src/duration.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { parseDuration } from "../src/duration.mjs";

test("hours and minutes together", () => {
  assert.equal(parseDuration("1h30m"), 90);
  assert.equal(parseDuration("2h5m"), 125);
});
`,
    },
    cases: { reported_failure: "hours and minutes together" },
    inputs: {},
  },
  oracle: T + js`import { parseDuration } from "../src/duration.mjs";

test("every allowed combination", () => {
  for (const d of [null, 0, 1, 12]) {
    for (const h of [null, 0, 3, 30]) {
      for (const m of [null, 0, 7, 90]) {
        if (d === null && h === null && m === null) continue;
        const text = (d === null ? "" : d + "d") + (h === null ? "" : h + "h") + (m === null ? "" : m + "m");
        assert.equal(parseDuration(text), (d ?? 0) * 24 * 60 + (h ?? 0) * 60 + (m ?? 0), text);
      }
    }
  }
});

test("everything else is refused", () => {
  const bad = ["", " ", "h", "30", "1h1h", "30m1h", "1h2d", "1h 30m", " 1h", "1h ", "1.5h", "-1h", "1h30", "1x", "1h30m!", "1hour", "1H"];
  for (const text of bad) assert.throws(() => parseDuration(text), RangeError, JSON.stringify(text));
});
`,
  candidates: [
    {
      name: "correct-one-expression",
      correct: true,
      why: "Anchored, in order, each unit once, and at least one part.",
      files: {
        "src/duration.mjs": durHead + js`
export function parseDuration(text) {
  const match = /^(?=.)(?:([0-9]+)d)?(?:([0-9]+)h)?(?:([0-9]+)m)?$/.exec(text);
  if (!match) throw new RangeError("not a duration");
  const [days, hours, minutes] = match.slice(1).map((part) => Number(part ?? 0));
  return (days * 24 + hours) * 60 + minutes;
}
`,
      },
    },
    {
      name: "correct-reader",
      correct: true,
      why: "Reads the parts one after the other and accepts only a smaller unit next.",
      files: {
        "src/duration.mjs": durHead + js`
const UNITS = ["d", "h", "m"];
const MINUTES = { d: 1440, h: 60, m: 1 };

export function parseDuration(text) {
  const part = /([0-9]+)([dhm])/y;
  let total = 0;
  let nextUnit = 0;
  let position = 0;
  do {
    part.lastIndex = position;
    const match = part.exec(text);
    if (!match || UNITS.indexOf(match[2]) < nextUnit) throw new RangeError("not a duration");
    total += Number(match[1]) * MINUTES[match[2]];
    nextUnit = UNITS.indexOf(match[2]) + 1;
    position = part.lastIndex;
  } while (position < text.length);
  return total;
}
`,
      },
    },
    {
      name: "sum-of-all-matches",
      correct: false,
      why: "Ignores the text between the parts and their order, so \"1h 30m!\" and \"30m1h\" are accepted.",
      files: {
        "src/duration.mjs": durHead + js`
const MINUTES = { d: 1440, h: 60, m: 1 };

export function parseDuration(text) {
  const parts = [...text.matchAll(/([0-9]+)([dhm])/g)];
  if (parts.length === 0) throw new RangeError("not a duration");
  return parts.reduce((sum, [, count, unit]) => sum + Number(count) * MINUTES[unit], 0);
}
`,
      },
    },
    {
      name: "empty-text-is-zero",
      correct: false,
      why: "All parts are optional, so an empty text gives 0 minutes and not a RangeError.",
      files: {
        "src/duration.mjs": durHead + js`
export function parseDuration(text) {
  const match = /^(?:([0-9]+)d)?(?:([0-9]+)h)?(?:([0-9]+)m)?$/.exec(text);
  if (!match) throw new RangeError("not a duration");
  const [, days = 0, hours = 0, minutes = 0] = match;
  return Number(days) * 1440 + Number(hours) * 60 + Number(minutes);
}
`,
      },
    },
    {
      name: "hours-and-minutes-only",
      correct: false,
      why: "Days worked before and are documented, now \"2d\" is refused.",
      files: {
        "src/duration.mjs": durHead + js`
export function parseDuration(text) {
  const match = /^(?:([0-9]+)h)?(?:([0-9]+)m)?$/.exec(text);
  if (!match || text === "") throw new RangeError("not a duration");
  return Number(match[1] ?? 0) * 60 + Number(match[2] ?? 0);
}
`,
      },
    },
  ],
};

export default [bill, card, duration];
