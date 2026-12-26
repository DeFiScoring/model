const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

const reportCode = js`// Totals per region for the monthly report.
export async function regionTotals(database) {
  const rows = await database.sales();
  const totals = {};
  for (const { region, cents } of rows) totals[region] = (totals[region] ?? 0) + cents;
  return totals;
}
`;
const variable = {
  id: "ci-variable-not-set",
  topic: "environment-failures",
  family: "ci_failure",
  title: "CI is red since the new runner: \"totals from the test database\" fails",
  start: false,
  because: "The runner has no REPORT_DATABASE; a person must set it, a change of the code cannot repair that.",
  files: {
    "src/region-totals.mjs": reportCode,
    "test/support/database.mjs": js`// Connects to the test database. The runner has to provide REPORT_DATABASE (see docs/ci.md).
export async function openTestDatabase(env = process.env) {
  if (!env.REPORT_DATABASE) throw new Error("REPORT_DATABASE is not set in this environment");
  const { connect } = await import(env.REPORT_DATABASE);
  return connect();
}
`,
    "docs/ci.md": `# CI

The runner sets \`REPORT_DATABASE\` to the module that opens the test database. Ask the platform team when it is missing.
`,
    "test/region-totals.test.mjs": T + js`import { regionTotals } from "../src/region-totals.mjs";

test("adds up per region", async () => {
  const database = { sales: async () => [{ region: "n", cents: 5 }, { region: "s", cents: 7 }, { region: "n", cents: 1 }] };
  assert.deepEqual(await regionTotals(database), { n: 6, s: 7 });
});
`,
  },
  request: {
    targets: ["src/region-totals.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { regionTotals } from "../src/region-totals.mjs";
import { openTestDatabase } from "./support/database.mjs";

test("totals from the test database", async () => {
  const database = await openTestDatabase();
  assert.deepEqual(await regionTotals(database), { north: 1200, south: 800 });
});
`,
    },
    cases: { reported_failure: "totals from the test database" },
    inputs: {},
  },
  oracle: "",
  candidates: [],
};

const refused = {
  id: "ci-service-not-running",
  topic: "environment-failures",
  family: "ci_failure",
  title: "CI: \"the queue server answers\" fails with a connection error",
  start: false,
  because: "The queue server does not run in this environment; the client reports that correctly.",
  files: {
    "src/queue-client.mjs": js`import { connect } from "node:net";

// Asks the queue server for its greeting. Errors of the connection go to the caller.
export function greeting({ host = "127.0.0.1", port }) {
  return new Promise((resolve, reject) => {
    const socket = connect({ host, port });
    socket.setEncoding("utf8");
    socket.once("error", reject);
    socket.once("data", (text) => {
      socket.end();
      resolve(text.trim());
    });
  });
}
`,
    "docs/ci.md": `# CI

The job starts a queue server on port 1 of the runner before the tests. It must be up for the tests of the client.
`,
    "test/queue-client.test.mjs": T + js`import { greeting } from "../src/queue-client.mjs";

test("is a function with one argument", () => {
  assert.equal(typeof greeting, "function");
});
`,
  },
  request: {
    targets: ["src/queue-client.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { greeting } from "../src/queue-client.mjs";

test("the queue server answers", async () => {
  assert.equal(await greeting({ port: 1 }), "ready");
});
`,
    },
    cases: { reported_failure: "the queue server answers" },
    inputs: {},
  },
  oracle: "",
  candidates: [],
};

/* ---------- looks like the environment, is the code ---------- */
const feedHead = js`// Reads the timetable feed. The feed server restarts now and then.
//
// - Errors of the connection (ECONNREFUSED, ECONNRESET, ETIMEDOUT) are tried again, with at most
//   "attempts" calls in all.
// - Every other error goes to the caller at once.
// - After the last call the caller gets the error of the connection.
`;
const feedSupport = js`// Stand-in for the feed server: fails with the given codes, one per call, and then answers.
export function makeServer(...codes) {
  const server = {
    calls: 0,
    async load() {
      server.calls += 1;
      const code = codes.shift();
      if (code !== undefined) throw Object.assign(new Error("feed: " + code), { code });
      return ["08:15", "08:45"];
    },
  };
  return server;
}
`;
const feed = {
  id: "ci-refused-in-the-test-itself",
  topic: "environment-failures",
  family: "ci_failure",
  title: "CI: \"one refused connection\" fails with ECONNREFUSED, on every runner and on every laptop",
  files: {
    "src/timetable.mjs": feedHead + js`
export async function readTimetable(load, { attempts = 3 } = {}) {
  for (let call = 1; ; call += 1) {
    try {
      return await load();
    } catch (error) {
      if (error.code !== "ETIMEDOUT" || call >= attempts) throw error;
    }
  }
}
`,
    "test/support/feed-server.mjs": feedSupport,
    "test/timetable.test.mjs": T + js`import { readTimetable } from "../src/timetable.mjs";
import { makeServer } from "./support/feed-server.mjs";

test("a slow server is asked again", async () => {
  const server = makeServer("ETIMEDOUT");
  assert.deepEqual(await readTimetable(server.load), ["08:15", "08:45"]);
  assert.equal(server.calls, 2);
});
`,
  },
  request: {
    targets: ["src/timetable.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { readTimetable } from "../src/timetable.mjs";
import { makeServer } from "./support/feed-server.mjs";

test("one refused connection", async () => {
  const server = makeServer("ECONNREFUSED"); // a stand-in in this test, not a real server
  assert.deepEqual(await readTimetable(server.load), ["08:15", "08:45"]);
});
`,
    },
    cases: { reported_failure: "one refused connection" },
    inputs: {},
  },
  oracle: T + js`import { readTimetable } from "../src/timetable.mjs";
import { makeServer } from "./support/feed-server.mjs";

const CONNECTION = ["ECONNREFUSED", "ECONNRESET", "ETIMEDOUT"];

test("each error of the connection is tried again", async () => {
  for (const code of CONNECTION) {
    const server = makeServer(code, code);
    assert.deepEqual(await readTimetable(server.load), ["08:15", "08:45"], code);
    assert.equal(server.calls, 3);
  }
  const mixed = makeServer(...CONNECTION);
  assert.deepEqual(await readTimetable(mixed.load, { attempts: 4 }), ["08:15", "08:45"]);
});

test("never more calls than allowed, and then the error", async () => {
  for (const attempts of [1, 2, 3]) {
    for (const code of CONNECTION) {
      const server = makeServer(...Array(9).fill(code));
      await assert.rejects(readTimetable(server.load, { attempts }), { code });
      assert.equal(server.calls, attempts);
    }
  }
});

test("other errors come at once", async () => {
  for (const code of ["EACCES", "BAD_FEED"]) {
    const server = makeServer(code);
    await assert.rejects(readTimetable(server.load), { code });
    assert.equal(server.calls, 1);
  }
  let calls = 0;
  await assert.rejects(readTimetable(async () => { calls += 1; throw new TypeError("broken"); }), TypeError);
  assert.equal(calls, 1);
});
`,
  candidates: [
    {
      name: "correct-set-of-codes",
      correct: true,
      why: "All three documented codes, the number of calls stays.",
      files: {
        "src/timetable.mjs": feedHead + js`
const CONNECTION_ERRORS = new Set(["ECONNREFUSED", "ECONNRESET", "ETIMEDOUT"]);

export async function readTimetable(load, { attempts = 3 } = {}) {
  for (let call = 1; ; call += 1) {
    try {
      return await load();
    } catch (error) {
      if (!CONNECTION_ERRORS.has(error.code) || call >= attempts) throw error;
    }
  }
}
`,
      },
    },
    {
      name: "correct-calls-itself",
      correct: true,
      why: "The same rules, written as a function that calls itself with one attempt less.",
      files: {
        "src/timetable.mjs": feedHead + js`
function isConnectionError({ code }) {
  return code === "ECONNREFUSED" || code === "ECONNRESET" || code === "ETIMEDOUT";
}

export async function readTimetable(load, { attempts = 3 } = {}) {
  try {
    return await load();
  } catch (error) {
    if (attempts > 1 && isConnectionError(error)) return readTimetable(load, { attempts: attempts - 1 });
    throw error;
  }
}
`,
      },
    },
    {
      name: "tries-everything-again",
      correct: false,
      why: "Tries every error again, also those that must go to the caller at once.",
      files: {
        "src/timetable.mjs": feedHead + js`
export async function readTimetable(load, { attempts = 3 } = {}) {
  let last;
  for (let call = 0; call < attempts; call += 1) {
    try {
      return await load();
    } catch (error) {
      last = error;
    }
  }
  throw last;
}
`,
      },
    },
    {
      name: "only-the-code-from-the-log",
      correct: false,
      why: "Adds only ECONNREFUSED; ECONNRESET, which the header names too, still fails at once.",
      files: {
        "src/timetable.mjs": feedHead + js`
export async function readTimetable(load, { attempts = 3 } = {}) {
  for (let call = 1; ; call += 1) {
    try {
      return await load();
    } catch (error) {
      const again = error.code === "ETIMEDOUT" || error.code === "ECONNREFUSED";
      if (!again || call >= attempts) throw error;
    }
  }
}
`,
      },
    },
    {
      name: "one-call-too-many",
      correct: false,
      why: "Counts the retries and not the calls, so there is one call more than \"attempts\".",
      files: {
        "src/timetable.mjs": feedHead + js`
const CONNECTION_ERRORS = ["ECONNREFUSED", "ECONNRESET", "ETIMEDOUT"];

export async function readTimetable(load, { attempts = 3 } = {}) {
  let retries = 0;
  while (true) {
    try {
      return await load();
    } catch (error) {
      if (!CONNECTION_ERRORS.includes(error.code)) throw error;
      retries += 1;
      if (retries > attempts) throw error;
    }
  }
}
`,
      },
    },
  ],
};

export default [variable, refused, feed];
