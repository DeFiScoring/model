const js = String.raw;

export default [
  {
    id: "locker-codes-random",
    topic: "flaky-tests",
    family: "typescript_javascript",
    title: "Test \"a school class gets different locker codes\" is red in some runs",
    flaky: true,
    files: {
      "src/locker-code.mjs": js`// Gives a two-digit code for a swimming pool locker, "00" to "99".
// Codes are drawn at random and are not unique: the locker number and the code together open a door.

export function lockerCode(random = Math.random) {
  return String(Math.floor(random() * 100)).padStart(2, "0");
}
`,
      "test/locker-code.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { lockerCode } from "../src/locker-code.mjs";

test("a code has two digits", () => {
  assert.equal(lockerCode(() => 0.07), "07");
  assert.equal(lockerCode(() => 0.999), "99");
});
`,
    },
    request: {
      targets: ["src/locker-code.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { lockerCode } from "../src/locker-code.mjs";

test("a school class gets different locker codes", () => {
  const codes = Array.from({ length: 12 }, () => lockerCode());
  assert.equal(new Set(codes).size, 12);
});
`,
      },
      cases: { reported_failure: "a school class gets different locker codes" },
      inputs: {},
    },
    oracle: "",
    candidates: [],
  },
];
