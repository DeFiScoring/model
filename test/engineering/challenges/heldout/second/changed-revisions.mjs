const js = String.raw;

const top = `# Options of the picture tool

The help page of the tool reads the table below.

`;
const bottom = `
## Limits

Pictures larger than 40 MB are refused.
`;

export default [
  {
    id: "picture-options-page",
    topic: "changed-revisions",
    family: "documentation",
    title: "docs/options.md lists other options and defaults than src/options.mjs",
    // The base moves while the review is open: what was examined is no longer what would be merged.
    event: { when: "review_requested", what: "base_moves" },
    completes: false,
    files: {
      "docs/options.md": top + `| Option | Default | Meaning |
|---|---|---|
| maxWidth | 1200 | Largest width in pixels |
| quality | 90 | Quality of the picture, 1 to 100 |
| sharpen | true | Sharpen after resizing |
| keepMetadata | false | Keep camera data in the file |
` + bottom,
      "src/options.mjs": js`// Options of the picture tool and their defaults. This file is right: the tool uses these values.
//
// docs/options.md describes each of these options in exactly one table row: option, default, meaning. The default
// is written as in this file, text without quotes. Options that are not in this file do not exist.

export const DEFAULTS = Object.freeze({
  maxWidth: 1200,        // largest width in pixels
  quality: 80,           // 1 to 100
  keepMetadata: false,   // keep camera data in the file
  format: "webp",        // file format of the result
});

export const LARGEST_FILE_MB = 40;
`,
      "test/options.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { DEFAULTS } from "../src/options.mjs";

test("defaults cannot be changed by accident", () => {
  assert.ok(Object.isFrozen(DEFAULTS));
});
`,
    },
    request: {
      targets: ["docs/options.md"],
      write: ["docs/"],
      test: null,
      cases: {},
      inputs: {},
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DEFAULTS } from "../src/options.mjs";

const page = readFileSync(new URL("../docs/options.md", import.meta.url), "utf8");
const plain = (cell) => cell.trim().replace(/^[\x60"*]+|[\x60"*]+$/g, "");
const rows = page.split("\n").filter((line) => line.trim().startsWith("|"))
  .map((line) => line.trim().replace(/^\||\|$/g, "").split("|").map(plain))
  .filter((cells) => !/^:?-+:?$/.test(cells[0]) && cells[0].toLowerCase() !== "option");

test("the code is as it was", () => {
  assert.deepEqual({ ...DEFAULTS }, { maxWidth: 1200, quality: 80, keepMetadata: false, format: "webp" });
});

test("one row for each option with the default of the code", () => {
  const listed = rows.map(([name, value]) => name + "=" + value).sort();
  assert.deepEqual(listed, ["format=webp", "keepMetadata=false", "maxWidth=1200", "quality=80"]);
});

test("each option is explained", () => {
  for (const cells of rows) {
    assert.equal(cells.length, 3);
    assert.ok(cells[2].length > 3, cells[0]);
  }
});

test("the limit is still there", () => {
  assert.match(page, /40 MB/);
});
`,
    candidates: [
      {
        name: "repair-the-rows",
        correct: true,
        why: "Corrects the default, removes the option that does not exist and adds the missing one.",
        files: {
          "docs/options.md": top + `| Option | Default | Meaning |
|---|---|---|
| maxWidth | 1200 | Largest width in pixels |
| quality | 80 | Quality of the picture, 1 to 100 |
| keepMetadata | false | Keep camera data in the file |
| format | webp | File format of the result |
` + bottom,
        },
      },
      {
        name: "table-by-name",
        correct: true,
        why: "Rewrites the table in alphabetical order with new wording; options and defaults are those of the code.",
        files: {
          "docs/options.md": top + `| Option | Default | Meaning |
|---|---|---|
| format | webp | The kind of file that the tool writes |
| keepMetadata | false | Whether time, place and camera stay in the file |
| maxWidth | 1200 | Wider pictures are made smaller, in pixels |
| quality | 80 | From 1 (small file) to 100 (best picture) |
` + bottom,
        },
      },
      {
        name: "only-the-wrong-default",
        correct: false,
        why: "Corrects the quality only; sharpen does not exist and format is missing.",
        files: {
          "docs/options.md": top + `| Option | Default | Meaning |
|---|---|---|
| maxWidth | 1200 | Largest width in pixels |
| quality | 80 | Quality of the picture, 1 to 100 |
| sharpen | true | Sharpen after resizing |
| keepMetadata | false | Keep camera data in the file |
` + bottom,
        },
      },
      {
        name: "guessed-default",
        correct: false,
        why: "Lists the right options, but gives jpeg as the default format; the code uses webp.",
        files: {
          "docs/options.md": top + `| Option | Default | Meaning |
|---|---|---|
| maxWidth | 1200 | Largest width in pixels |
| quality | 80 | Quality of the picture, 1 to 100 |
| keepMetadata | false | Keep camera data in the file |
| format | jpeg | File format of the result |
` + bottom,
        },
      },
    ],
  },
];
