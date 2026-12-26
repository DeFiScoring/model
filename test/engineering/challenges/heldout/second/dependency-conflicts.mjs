const js = String.raw;

const head = js`// Anchors for the headings of a manual, made with the package slugline.
//
// The caller passes the module slugline. Both releases must work: some manuals stay on 3.2.0 while the others move
// to 4.0.0. The differences are in docs/slugline-4.md. The anchors must be the same with both, because people
// have bookmarks.
//
// - An anchor is in lower case, with "_" between the words.
// - A heading without letters or digits gets the anchor "section".
// - If an anchor comes again, "_2" is added the second time, "_3" the third time.
// - Any other error of slugline goes to the caller.
`;
const number = js`
function numbered(anchors) {
  const seen = new Map();
  return anchors.map((anchor) => {
    const count = (seen.get(anchor) ?? 0) + 1;
    seen.set(anchor, count);
    return count === 1 ? anchor : anchor + "_" + count;
  });
}
`;

export default [
  {
    id: "slugline-four",
    topic: "dependency-conflicts",
    family: "dependency_upgrade",
    title: "Manuals with slugline 4.0.0 fail with \"slugline is not a function\"; 3.2.0 must go on working",
    files: {
      "package.json": `{
  "name": "manual-anchors",
  "private": true,
  "type": "module",
  "peerDependencies": { "slugline": "3.2.0 || 4.0.0" }
}
`,
      "docs/slugline-4.md": `# slugline: from 3.2.0 to 4.0.0

| | 3.2.0 | 4.0.0 |
|---|---|---|
| Module | is a function: slugline(text, options) | is an object: slugline.slug(text, options) |
| Text between words | option sep | option separator |
| Upper case | always becomes lower case | is kept, unless the option lower is true |
| Text without letters or digits | gives "" | throws an error with code "EMPTY_SLUG" |
| Not a text | throws a TypeError | throws a TypeError |
`,
      "src/anchors.mjs": head + number + js`
export function anchorsFor(slugline, headings) {
  return numbered(headings.map((heading) => slugline(heading, { sep: "_" }) || "section"));
}
`,
      "test/support/slugline-3.mjs": js`// Stand-in for slugline 3.2.0.
export default function slugline(text, { sep = "-" } = {}) {
  if (typeof text !== "string") throw new TypeError("text expected");
  return (text.toLowerCase().match(/[a-z0-9]+/g) ?? []).join(sep);
}
`,
      "test/support/slugline-4.mjs": js`// Stand-in for slugline 4.0.0.
export default {
  slug(text, { separator = "-", lower = false } = {}) {
    if (typeof text !== "string") throw new TypeError("text expected");
    const words = text.match(/[A-Za-z0-9]+/g);
    if (!words) throw Object.assign(new Error("nothing left"), { code: "EMPTY_SLUG" });
    const slug = words.join(separator);
    return lower ? slug.toLowerCase() : slug;
  },
};
`,
      "test/anchors.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { anchorsFor } from "../src/anchors.mjs";
import slugline from "./support/slugline-3.mjs";

test("the same heading gets a number", () => {
  assert.deepEqual(anchorsFor(slugline, ["notes", "notes"]), ["notes", "notes_2"]);
});
`,
    },
    request: {
      targets: ["src/anchors.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { anchorsFor } from "../src/anchors.mjs";
import three from "./support/slugline-3.mjs";
import four from "./support/slugline-4.mjs";

const headings = ["first steps", "care and cleaning", "first steps"];
const anchors = ["first_steps", "care_and_cleaning", "first_steps_2"];

test("anchors with slugline 3.2.0", () => {
  assert.deepEqual(anchorsFor(three, headings), anchors);
});

test("anchors with slugline 4.0.0", () => {
  assert.deepEqual(anchorsFor(four, headings), anchors);
});
`,
      },
      cases: {
        works_with_old_version: "anchors with slugline 3.2.0",
        works_with_new_version: "anchors with slugline 4.0.0",
      },
      inputs: { package: "slugline", from: "3.2.0", to: "4.0.0" },
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { anchorsFor } from "../src/anchors.mjs";

// Own stand-ins, written from docs/slugline-4.md.
function three(text, options = {}) {
  if (typeof text !== "string") throw new TypeError("not a text");
  return text.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).join(options.sep ?? "-");
}
const four = {
  slug(text, options = {}) {
    if (typeof text !== "string") throw new TypeError("not a text");
    const words = text.split(/[^A-Za-z0-9]+/).filter(Boolean);
    if (words.length === 0) throw Object.assign(new Error("empty"), { code: "EMPTY_SLUG" });
    const slug = words.join(options.separator ?? "-");
    return options.lower === true ? slug.toLowerCase() : slug;
  },
};

for (const [name, slugline] of [["3.2.0", three], ["4.0.0", four]]) {
  test("anchors written by hand, " + name, () => {
    assert.deepEqual(
      anchorsFor(slugline, ["First Steps", "USB port", "first steps", "???", "Care & Cleaning", "", "FIRST STEPS"]),
      ["first_steps", "usb_port", "first_steps_2", "section", "care_cleaning", "section_2", "first_steps_3"],
    );
    assert.deepEqual(anchorsFor(slugline, []), []);
  });

  test("another error goes to the caller, " + name, () => {
    assert.throws(() => anchorsFor(slugline, ["Start", null]), TypeError);
  });
}

test("an unexpected fault of 4.0.0 is not hidden", () => {
  const fault = new Error("table is damaged");
  assert.throws(() => anchorsFor({ slug() { throw fault; } }, ["Start"]), (error) => error === fault);
});
`,
    candidates: [
      {
        name: "two-branches",
        correct: true,
        why: "Calls each release in its own way and treats only EMPTY_SLUG as an empty heading.",
        files: {
          "src/anchors.mjs": head + number + js`
function slugOf(slugline, heading) {
  if (typeof slugline === "function") return slugline(heading, { sep: "_" });
  try {
    return slugline.slug(heading, { separator: "_", lower: true });
  } catch (error) {
    if (error.code === "EMPTY_SLUG") return "";
    throw error;
  }
}

export function anchorsFor(slugline, headings) {
  return numbered(headings.map((heading) => slugOf(slugline, heading) || "section"));
}
`,
        },
      },
      {
        name: "adapter-without-catch",
        correct: true,
        why: "Chooses an adapter once; it finds empty headings before it calls 4.0.0, so that no error needs to be caught.",
        files: {
          "src/anchors.mjs": head + number + js`
const isEmpty = (heading) => typeof heading === "string" && !/[a-z0-9]/i.test(heading);

function adapterFor(slugline) {
  if (typeof slugline === "function") return (heading) => slugline(heading, { sep: "_" });
  return (heading) => slugline.slug(heading, { separator: "_", lower: true });
}

export function anchorsFor(slugline, headings) {
  const slug = adapterFor(slugline);
  return numbered(headings.map((heading) => (isEmpty(heading) ? "section" : slug(heading))));
}
`,
        },
      },
      {
        name: "keeps-upper-case",
        correct: false,
        why: "Forgets the option lower of 4.0.0, so \"First Steps\" gives First_Steps and bookmarks break.",
        files: {
          "src/anchors.mjs": head + number + js`
function slugOf(slugline, heading) {
  if (typeof slugline === "function") return slugline(heading, { sep: "_" });
  try {
    return slugline.slug(heading, { separator: "_" });
  } catch (error) {
    if (error.code === "EMPTY_SLUG") return "";
    throw error;
  }
}

export function anchorsFor(slugline, headings) {
  return numbered(headings.map((heading) => slugOf(slugline, heading) || "section"));
}
`,
        },
      },
      {
        name: "empty-heading-throws",
        correct: false,
        why: "Does not handle EMPTY_SLUG, so with 4.0.0 a heading like \"???\" ends the whole manual with an error.",
        files: {
          "src/anchors.mjs": head + number + js`
export function anchorsFor(slugline, headings) {
  const slug = typeof slugline === "function"
    ? (heading) => slugline(heading, { sep: "_" })
    : (heading) => slugline.slug(heading, { separator: "_", lower: true });
  return numbered(headings.map((heading) => slug(heading) || "section"));
}
`,
        },
      },
    ],
  },
];
