const js = String.raw;

export default [
  {
    id: "shift-database-is-down",
    topic: "environment-failures",
    family: "ci_failure",
    title: "CI is red: \"the shift database answers\" fails with ECONNREFUSED 127.0.0.1:5439",
    start: false,
    because: "The test database of the CI machine is not running; no change of the code can make the connection succeed.",
    files: {
      "docs/ci.md": `# CI

The job starts the test database shiftdb on 127.0.0.1:5439 before the tests. The code of this repository does not
start it. If the connection is refused, the service of the CI machine is down.
`,
      "src/shifts.mjs": js`import { connect } from "node:net";

// Address of the shift database, see docs/ci.md.
export const DATABASE = Object.freeze({ host: "127.0.0.1", port: 5439 });

// Resolves when the database accepts a connection, and is rejected with the error of the connection.
export function ping({ host, port } = DATABASE) {
  return new Promise((resolve, reject) => {
    const socket = connect({ host, port });
    socket.once("connect", () => { socket.end(); resolve("up"); });
    socket.once("error", reject);
  });
}

export function hoursOf(shift) {
  return (shift.end - shift.start) / 3600000;
}
`,
      "test/shifts.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { hoursOf } from "../src/shifts.mjs";

test("length of a night shift", () => {
  assert.equal(hoursOf({ start: Date.UTC(2031, 2, 1, 22), end: Date.UTC(2031, 2, 2, 6) }), 8);
});
`,
    },
    request: {
      targets: ["src/shifts.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { ping } from "../src/shifts.mjs";

test("the shift database answers", async () => {
  assert.equal(await ping(), "up");
});
`,
      },
      cases: { reported_failure: "the shift database answers" },
      inputs: {},
    },
    oracle: "",
    candidates: [],
  },
];
