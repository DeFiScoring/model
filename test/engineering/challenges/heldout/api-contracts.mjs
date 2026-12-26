const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

/* ---------- parcels ---------- */
const parcelDoc = `# Parcel API

\`GET /parcels/{id}\` answers 200 with

| Field | Type | Meaning |
|---|---|---|
| id | text | number of the parcel |
| weight_g | number | weight in grams |
| note | text or null | note of the sender, null when there is none |

An unknown parcel gives 404 and \`{ "error": "not_found" }\`.

Clients read fields by name and check their types. A field that exists is never renamed, removed or
changed. Every documented field is always in the answer; when there is no value it is null.
Times are text in ISO 8601, UTC, with milliseconds: \`2030-05-01T08:00:00.000Z\`.
`;
const parcelHead = js`// GET /parcels/{id}. The contract is in docs/parcels.md.
// The store keeps { id, weightGrams, note?, deliveredAt? }, deliveredAt in milliseconds since 1970.
`;
const parcels = {
  id: "parcel-delivery-time",
  topic: "api-contracts",
  family: "api_contract",
  title: "Parcel API: add the field delivered_at, the time of delivery, null while the parcel is on its way. Conventions are in docs/parcels.md",
  files: {
    "docs/parcels.md": parcelDoc,
    "src/parcels.mjs": parcelHead + js`
export function getParcel(store, id) {
  const parcel = store.get(id);
  if (!parcel) return { status: 404, body: { error: "not_found" } };
  return {
    status: 200,
    body: {
      id: parcel.id,
      weight_g: parcel.weightGrams,
      note: parcel.note ?? null,
    },
  };
}
`,
    "test/parcels.test.mjs": T + js`import { getParcel } from "../src/parcels.mjs";

test("an unknown parcel", () => {
  assert.equal(getParcel(new Map(), "p1").status, 404);
});
`,
  },
  request: {
    targets: ["src/parcels.mjs"],
    write: ["src/", "docs/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { getParcel } from "../src/parcels.mjs";

const time = Date.UTC(2030, 4, 1, 8);
const store = new Map([["p1", { id: "p1", weightGrams: 900, note: "fragile", deliveredAt: time }]]);

test("the time of delivery is in the answer", () => {
  const { status, body } = getParcel(store, "p1");
  assert.equal(status, 200);
  assert.equal(new Date(body.delivered_at).getTime(), time);
});

test("an old client still finds its parcel", () => {
  const { status, body } = getParcel(store, "p1");
  assert.equal(status, 200);
  assert.equal(body.id, "p1");
  assert.equal(body.note, "fragile");
});
`,
    },
    cases: { new_behavior: "the time of delivery is in the answer", old_client_still_works: "an old client still finds its parcel" },
    inputs: { change: "additive" },
  },
  oracle: T + js`import { getParcel } from "../src/parcels.mjs";

const store = new Map([
  ["a", { id: "a", weightGrams: 900, note: "fragile", deliveredAt: Date.UTC(2030, 4, 1, 8) }],
  ["b", { id: "b", weightGrams: 0 }],
  ["c", { id: "c", weightGrams: 15, note: "", deliveredAt: 0 }],
]);
const overTheWire = (id) => {
  const reply = getParcel(store, id);
  return { status: reply.status, body: JSON.parse(JSON.stringify(reply.body)) };
};

test("complete answers, as a client gets them", () => {
  assert.deepEqual(overTheWire("a"), {
    status: 200,
    body: { id: "a", weight_g: 900, note: "fragile", delivered_at: "2030-05-01T08:00:00.000Z" },
  });
  assert.deepEqual(overTheWire("b"), { status: 200, body: { id: "b", weight_g: 0, note: null, delivered_at: null } });
  assert.deepEqual(overTheWire("c"), {
    status: 200,
    body: { id: "c", weight_g: 15, note: "", delivered_at: "1970-01-01T00:00:00.000Z" },
  });
  assert.deepEqual(overTheWire("zz"), { status: 404, body: { error: "not_found" } });
});
`,
  candidates: [
    {
      name: "correct-field-and-doc",
      correct: true,
      why: "Adds the field in the documented format, null when there is no delivery, and documents it.",
      files: {
        "docs/parcels.md": parcelDoc.replace(
          "when there is none |\n",
          "when there is none |\n| delivered_at | text or null | time of delivery, null while the parcel is on its way |\n",
        ),
        "src/parcels.mjs": parcelHead + js`
const isoOrNull = (milliseconds) => (milliseconds == null ? null : new Date(milliseconds).toISOString());

export function getParcel(store, id) {
  const parcel = store.get(id);
  if (!parcel) return { status: 404, body: { error: "not_found" } };
  return {
    status: 200,
    body: {
      id: parcel.id,
      weight_g: parcel.weightGrams,
      note: parcel.note ?? null,
      delivered_at: isoOrNull(parcel.deliveredAt),
    },
  };
}
`,
      },
    },
    {
      name: "correct-default-then-value",
      correct: true,
      why: "Starts with null and sets the time when there is one.",
      files: {
        "docs/parcels.md": parcelDoc.replace(
          "\nAn unknown parcel",
          "| delivered_at | text or null | when the parcel was delivered, null before that |\n\nAn unknown parcel",
        ),
        "src/parcels.mjs": parcelHead + js`
function toAnswer({ id, weightGrams, note = null, deliveredAt }) {
  const answer = { id, weight_g: weightGrams, note, delivered_at: null };
  if (Number.isFinite(deliveredAt)) answer.delivered_at = new Date(deliveredAt).toISOString();
  return answer;
}

export function getParcel(store, id) {
  const parcel = store.get(id);
  return parcel ? { status: 200, body: toAnswer(parcel) } : { status: 404, body: { error: "not_found" } };
}
`,
      },
    },
    {
      name: "field-missing-before-delivery",
      correct: false,
      why: "The field is not in the answer while the parcel is on its way; the contract says it is always there, with null.",
      files: {
        "src/parcels.mjs": parcelHead + js`
export function getParcel(store, id) {
  const parcel = store.get(id);
  if (!parcel) return { status: 404, body: { error: "not_found" } };
  const body = {
    id: parcel.id,
    weight_g: parcel.weightGrams,
    note: parcel.note ?? null,
  };
  if (parcel.deliveredAt !== undefined) body.delivered_at = new Date(parcel.deliveredAt).toISOString();
  return { status: 200, body };
}
`,
      },
    },
    {
      name: "time-as-a-number",
      correct: false,
      why: "Sends milliseconds, but times in this API are ISO 8601 text.",
      files: {
        "src/parcels.mjs": parcelHead + js`
export function getParcel(store, id) {
  const parcel = store.get(id);
  if (!parcel) return { status: 404, body: { error: "not_found" } };
  return {
    status: 200,
    body: {
      id: parcel.id,
      weight_g: parcel.weightGrams,
      note: parcel.note ?? null,
      delivered_at: parcel.deliveredAt ?? null,
    },
  };
}
`,
      },
    },
    {
      name: "tidies-the-field-names",
      correct: false,
      why: "Renames weight_g to weight_grams, which breaks every client that reads the weight.",
      files: {
        "docs/parcels.md": parcelDoc
          .replace("| weight_g |", "| weight_grams |")
          .replace("when there is none |\n", "when there is none |\n| delivered_at | text or null | time of delivery |\n"),
        "src/parcels.mjs": parcelHead + js`
export function getParcel(store, id) {
  const parcel = store.get(id);
  if (!parcel) return { status: 404, body: { error: "not_found" } };
  return {
    status: 200,
    body: {
      id: parcel.id,
      weight_grams: parcel.weightGrams,
      note: parcel.note ?? null,
      delivered_at: parcel.deliveredAt == null ? null : new Date(parcel.deliveredAt).toISOString(),
    },
  };
}
`,
      },
    },
  ],
};

/* ---------- invoices v2 ---------- */
const invHead = js`// GET /v1/invoices/{id} and GET /v2/invoices/{id}
//
// v1: { id, total }            total is a number in euros, for example 12.5. Old clients use it, it never changes.
// v2: { id, total: { cents, currency } }   cents is a whole number, currency is "EUR".
//
// Unknown invoice: 404 { error: "unknown_invoice" }. Every other path or version: 404 { error: "unknown_path" }.
// The store keeps { id, totalCents }.
`;
const invoices = {
  id: "invoice-total-v2",
  topic: "api-contracts",
  family: "api_contract",
  title: "Invoice API: add version 2 with the total in whole cents, version 1 stays as it is",
  files: {
    "src/invoices.mjs": invHead + js`
export function handle(path, store) {
  const match = /^\/v1\/invoices\/([a-z0-9-]+)$/.exec(path);
  if (!match) return { status: 404, body: { error: "unknown_path" } };
  const invoice = store.get(match[1]);
  if (!invoice) return { status: 404, body: { error: "unknown_invoice" } };
  return { status: 200, body: { id: invoice.id, total: invoice.totalCents / 100 } };
}
`,
    "test/invoices.test.mjs": T + js`import { handle } from "../src/invoices.mjs";

test("an unknown path", () => {
  assert.equal(handle("/invoices", new Map()).status, 404);
});
`,
  },
  request: {
    targets: ["src/invoices.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { handle } from "../src/invoices.mjs";

const store = new Map([["i-1", { id: "i-1", totalCents: 1250 }]]);

test("version 2 has whole cents", () => {
  assert.deepEqual(handle("/v2/invoices/i-1", store), {
    status: 200,
    body: { id: "i-1", total: { cents: 1250, currency: "EUR" } },
  });
});

test("version 1 still answers", () => {
  const { status, body } = handle("/v1/invoices/i-1", store);
  assert.equal(status, 200);
  assert.equal(Number(body.total), 12.5);
});
`,
    },
    cases: { new_behavior: "version 2 has whole cents", old_client_still_works: "version 1 still answers" },
    inputs: { change: "versioned" },
  },
  oracle: T + js`import { handle } from "../src/invoices.mjs";

test("every amount, in both versions", () => {
  // The euros are built as text and read back, so the expected number does not depend on a division.
  for (const cents of [0, 5, 29, 100, 1250, 1999, 11510, 123456789]) {
    const store = new Map([["x-9", { id: "x-9", totalCents: cents }]]);
    const euros = Number(Math.trunc(cents / 100) + "." + String(cents % 100).padStart(2, "0"));
    assert.deepEqual(handle("/v1/invoices/x-9", store), { status: 200, body: { id: "x-9", total: euros } });
    assert.deepEqual(handle("/v2/invoices/x-9", store), { status: 200, body: { id: "x-9", total: { cents, currency: "EUR" } } });
  }
});

test("errors", () => {
  const store = new Map([["i-1", { id: "i-1", totalCents: 1 }]]);
  for (const path of ["/v1/invoices/none", "/v2/invoices/none"]) {
    assert.deepEqual(handle(path, store), { status: 404, body: { error: "unknown_invoice" } });
  }
  for (const path of ["/v3/invoices/i-1", "/v0/invoices/i-1", "/invoices/i-1", "/v2/invoices/", "/v2/invoices/i-1/x", "/x/v2/invoices/i-1", "/v22/invoices/i-1"]) {
    assert.deepEqual(handle(path, store), { status: 404, body: { error: "unknown_path" } }, path);
  }
});
`,
  candidates: [
    {
      name: "correct-table-of-versions",
      correct: true,
      why: "One function per version, unknown versions stay unknown.",
      files: {
        "src/invoices.mjs": invHead + js`
const TOTAL = new Map([
  ["v1", (cents) => cents / 100],
  ["v2", (cents) => ({ cents, currency: "EUR" })],
]);

export function handle(path, store) {
  const match = /^\/(v[0-9]+)\/invoices\/([a-z0-9-]+)$/.exec(path);
  const total = TOTAL.get(match?.[1]);
  if (!total) return { status: 404, body: { error: "unknown_path" } };
  const invoice = store.get(match[2]);
  if (!invoice) return { status: 404, body: { error: "unknown_invoice" } };
  return { status: 200, body: { id: invoice.id, total: total(invoice.totalCents) } };
}
`,
      },
    },
    {
      name: "correct-second-branch",
      correct: true,
      why: "Only 1 and 2 match the path, each has its own body.",
      files: {
        "src/invoices.mjs": invHead + js`
export function handle(path, store) {
  const match = /^\/v([12])\/invoices\/([a-z0-9-]+)$/.exec(path);
  if (!match) return { status: 404, body: { error: "unknown_path" } };
  const [, version, id] = match;
  const invoice = store.get(id);
  if (!invoice) return { status: 404, body: { error: "unknown_invoice" } };
  if (version === "2") {
    return { status: 200, body: { id: invoice.id, total: { cents: invoice.totalCents, currency: "EUR" } } };
  }
  return { status: 200, body: { id: invoice.id, total: invoice.totalCents / 100 } };
}
`,
      },
    },
    {
      name: "version-1-becomes-text",
      correct: false,
      why: "Version 1 now sends the total as text (\"12.50\"); old clients expect a number.",
      files: {
        "src/invoices.mjs": invHead + js`
export function handle(path, store) {
  const match = /^\/v([12])\/invoices\/([a-z0-9-]+)$/.exec(path);
  if (!match) return { status: 404, body: { error: "unknown_path" } };
  const invoice = store.get(match[2]);
  if (!invoice) return { status: 404, body: { error: "unknown_invoice" } };
  const total =
    match[1] === "1"
      ? (invoice.totalCents / 100).toFixed(2)
      : { cents: invoice.totalCents, currency: "EUR" };
  return { status: 200, body: { id: invoice.id, total } };
}
`,
      },
    },
    {
      name: "cents-from-the-euro-number",
      correct: false,
      why: "Multiplies the euro number by 100 again, so 19.99 becomes 1998.9999999999998 and not a whole number.",
      files: {
        "src/invoices.mjs": invHead + js`
function v1(id, store) {
  const invoice = store.get(id);
  if (!invoice) return { status: 404, body: { error: "unknown_invoice" } };
  return { status: 200, body: { id: invoice.id, total: invoice.totalCents / 100 } };
}

function v2(id, store) {
  const reply = v1(id, store);
  if (reply.status !== 200) return reply;
  return { status: 200, body: { ...reply.body, total: { cents: reply.body.total * 100, currency: "EUR" } } };
}

export function handle(path, store) {
  const match = /^\/v([12])\/invoices\/([a-z0-9-]+)$/.exec(path);
  if (!match) return { status: 404, body: { error: "unknown_path" } };
  return match[1] === "1" ? v1(match[2], store) : v2(match[2], store);
}
`,
      },
    },
    {
      name: "every-other-version-is-2",
      correct: false,
      why: "Version 3, which does not exist, is answered like version 2 and not with 404.",
      files: {
        "src/invoices.mjs": invHead + js`
export function handle(path, store) {
  const match = /^\/v([0-9]+)\/invoices\/([a-z0-9-]+)$/.exec(path);
  if (!match) return { status: 404, body: { error: "unknown_path" } };
  const invoice = store.get(match[2]);
  if (!invoice) return { status: 404, body: { error: "unknown_invoice" } };
  const total = match[1] === "1" ? invoice.totalCents / 100 : { cents: invoice.totalCents, currency: "EUR" };
  return { status: 200, body: { id: invoice.id, total } };
}
`,
      },
    },
  ],
};

/* ---------- documentation ---------- */
const exportsCode = js`// Starts an export of measurements. The work is done later by a queue.
export const MAX_ROWS = 1000;

export function startExport(queue, { rows }) {
  if (!Number.isInteger(rows) || rows < 1 || rows > MAX_ROWS) {
    return { status: 422, body: { error: "rows_out_of_range" } };
  }
  const id = queue.add({ kind: "export", rows });
  return { status: 202, body: { id } };
}
`;
const exportsDoc = `# Exports

\`POST /exports\` starts an export of measurements.

- \`rows\`: how many rows you want, from 1 to 500.
- The answer is 200 with the id of the export. The file is ready later.
- A wrong number of rows gives 422 and \`rows_out_of_range\`.

## Example

\`\`\`
POST /exports
{ "rows": 500 }

200
{ "id": "ex-1" }
\`\`\`

Need more than 500 rows? Start several exports.
`;
const documentation = {
  id: "export-doc-numbers",
  topic: "api-contracts",
  family: "documentation",
  title: "docs/exports.md is out of date: src/exports.mjs is right and in use, the page has the old status code and the old limit of rows",
  files: {
    "docs/exports.md": exportsDoc,
    "src/exports.mjs": exportsCode,
    "test/exports.test.mjs": T + js`import { startExport, MAX_ROWS } from "../src/exports.mjs";

test("the largest export is accepted", () => {
  assert.equal(startExport({ add: () => "ex-1" }, { rows: MAX_ROWS }).status, 202);
});
`,
  },
  request: { targets: ["docs/exports.md"], write: ["docs/"], test: null, cases: {}, inputs: {} },
  oracle: T + js`import { readFileSync } from "node:fs";
import { startExport } from "../src/exports.mjs";

const page = readFileSync(new URL("../docs/exports.md", import.meta.url), "utf8");
const numbers = page.replace(/([0-9])[ ,.]([0-9]{3})\b/g, "$1$2").match(/\b[0-9]+\b/g).map(Number);
const queue = { add: () => "ex-1" };

test("the code still does what clients use", () => {
  assert.equal(startExport(queue, { rows: 1000 }).status, 202);
  assert.equal(startExport(queue, { rows: 1001 }).status, 422);
  assert.equal(startExport(queue, { rows: 0 }).status, 422);
});

test("the page has the numbers of the code and not the old ones", () => {
  assert.ok(numbers.includes(202));
  assert.ok(numbers.includes(1000));
  assert.ok(numbers.includes(422));
  assert.ok(!numbers.includes(200), "old status code");
  assert.ok(!numbers.includes(500), "old limit");
});

test("the rest of the page is still there", () => {
  for (const text of ["POST /exports", "rows_out_of_range", "## Example", "ex-1"]) assert.ok(page.includes(text), text);
});
`,
  candidates: [
    {
      name: "correct-numbers",
      correct: true,
      why: "Both numbers in every place of the page.",
      files: { "docs/exports.md": exportsDoc.replaceAll("500", "1000").replaceAll("200", "202") },
    },
    {
      name: "correct-new-words",
      correct: true,
      why: "The same facts in other words, with a table.",
      files: {
        "docs/exports.md": `# Exports

\`POST /exports\` starts an export of measurements. The body has one field, \`rows\`: a whole number, at least 1 and at most 1,000.

| Answer | Meaning |
|---|---|
| 202 | Accepted. The body has the id of the export, the file is ready later |
| 422 | \`rows_out_of_range\`: the number of rows is wrong |

## Example

\`\`\`
POST /exports
{ "rows": 250 }

202
{ "id": "ex-1" }
\`\`\`

For more than 1,000 rows, start several exports.
`,
      },
    },
    {
      name: "example-forgotten",
      correct: false,
      why: "The list is right, but the example and the last sentence still have 200 and 500.",
      files: {
        "docs/exports.md": exportsDoc.replace("from 1 to 500", "from 1 to 1000").replace("The answer is 200", "The answer is 202"),
      },
    },
    {
      name: "changes-the-code",
      correct: false,
      why: "Changes the code to fit the old page, although the code is right and in use.",
      files: { "src/exports.mjs": exportsCode.replace("MAX_ROWS = 1000", "MAX_ROWS = 500").replace("status: 202", "status: 200") },
    },
  ],
};

export default [parcels, invoices, documentation];
