const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

const jitter = {
  id: "retry-pause-by-chance",
  topic: "flaky-tests",
  family: "node_service",
  title: "Third retry sometimes waits longer than 800 ms",
  flaky: true,
  files: {
    "src/retry-pause.mjs": js`// Pause before a retry, in milliseconds. The base doubles with each attempt (0, 1, 2, …).
// The pause is spread by chance between 50% and 150% of that, so that clients do not all come back together.
const BASE_MS = 200;

export function retryPause(attempt) {
  if (!Number.isInteger(attempt) || attempt < 0) throw new RangeError("attempt must be 0 or more");
  return Math.round(BASE_MS * 2 ** attempt * (0.5 + Math.random()));
}
`,
    "test/retry-pause.test.mjs": T + js`import { retryPause } from "../src/retry-pause.mjs";

test("the pause is in the documented range", () => {
  for (let i = 0; i < 50; i += 1) {
    const pause = retryPause(1);
    assert.ok(pause >= 200 && pause <= 600);
  }
});
`,
  },
  request: {
    targets: ["src/retry-pause.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { retryPause } from "../src/retry-pause.mjs";

test("the third pause is at most 800 ms", () => {
  assert.ok(retryPause(2) <= 800);
});

test("a wrong attempt is refused", () => {
  assert.throws(() => retryPause(-1), RangeError);
});
`,
    },
    cases: { reported_failure: "the third pause is at most 800 ms", error_is_reported: "a wrong attempt is refused" },
    inputs: {},
  },
  oracle: "",
  candidates: [],
};

const clock = {
  id: "notice-cache-real-clock",
  topic: "flaky-tests",
  family: "kv_cache",
  title: "Second read of the notice sometimes goes to the database",
  flaky: true,
  files: {
    "src/notice.mjs": js`// The notice on the start page. The cache key changes with every period, so a new notice is seen in the next period.
export async function readNotice({ kv, db, periodMs, now = Date.now }) {
  const key = "notice:" + Math.floor(now() / periodMs);
  const cached = await kv.get(key);
  if (cached !== null) return cached;
  const text = await db.notice();
  await kv.put(key, text, { expirationTtl: 60 });
  return text;
}
`,
    "test/support/stores.mjs": js`export function makeStores(text) {
  const entries = new Map();
  return {
    kv: {
      get: async (key) => entries.get(key) ?? null,
      put: async (key, value) => void entries.set(key, value),
    },
    db: {
      reads: 0,
      text,
      async notice() {
        this.reads += 1;
        return this.text;
      },
    },
  };
}
`,
    "test/notice.test.mjs": T + js`import { readNotice } from "../src/notice.mjs";
import { makeStores } from "./support/stores.mjs";

test("reads the notice", async () => {
  assert.equal(await readNotice({ ...makeStores("open"), periodMs: 1000, now: () => 5 }), "open");
});
`,
  },
  request: {
    targets: ["src/notice.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { setTimeout as sleep } from "node:timers/promises";
import { readNotice } from "../src/notice.mjs";
import { makeStores } from "./support/stores.mjs";

test("the second read uses the cache", async () => {
  const stores = makeStores("open");
  await readNotice({ ...stores, periodMs: 100 });
  await sleep(50);
  await readNotice({ ...stores, periodMs: 100 });
  assert.equal(stores.db.reads, 1);
});

test("a new notice is seen in the next period", async () => {
  const stores = makeStores("open");
  await readNotice({ ...stores, periodMs: 100, now: () => 0 });
  stores.db.text = "closed";
  assert.equal(await readNotice({ ...stores, periodMs: 100, now: () => 100 }), "closed");
});
`,
    },
    cases: { changed_value_is_seen: "a new notice is seen in the next period", second_read_is_cached: "the second read uses the cache" },
    inputs: { max_age_seconds: 60 },
  },
  oracle: "",
  candidates: [],
};

/* ---------- looks flaky, is not ---------- */
const quizHead = js`// Mixes the questions of a quiz. random() gives a number from 0 up to, but not including, 1.
//
// Every question is in the result exactly once, every order is equally likely, and the list of the
// caller stays as it is.
`;
const quiz = {
  id: "quiz-order-fixed-chance",
  topic: "flaky-tests",
  family: "typescript_javascript",
  title: "Some players see an empty question in the mixed quiz",
  files: {
    "src/mix-questions.mjs": quizHead + js`
export function mixQuestions(questions, random = Math.random) {
  const rest = [...questions];
  const mixed = [];
  while (mixed.length < questions.length) {
    const at = Math.round(random() * rest.length);
    mixed.push(rest.splice(at, 1)[0]);
  }
  return mixed;
}
`,
    "test/support/chance.mjs": js`// Gives the numbers of the list in turn, again and again. The same list gives the same mix every time.
export function fixedChance(...numbers) {
  let next = 0;
  return () => numbers[next++ % numbers.length];
}
`,
    "test/mix-questions.test.mjs": T + js`import { mixQuestions } from "../src/mix-questions.mjs";

test("an empty quiz", () => {
  assert.deepEqual(mixQuestions([]), []);
});
`,
  },
  request: {
    targets: ["src/mix-questions.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { mixQuestions } from "../src/mix-questions.mjs";
import { fixedChance } from "./support/chance.mjs";

test("no question is empty", () => {
  const mixed = mixQuestions(["q1", "q2", "q3", "q4"], fixedChance(0.99, 0.5, 0.2));
  assert.ok(mixed.length > 0);
  assert.ok(!mixed.includes(undefined));
});
`,
    },
    cases: { reported_failure: "no question is empty" },
    inputs: {},
  },
  oracle: T + js`import { mixQuestions } from "../src/mix-questions.mjs";

// Tries every combination of 12 evenly spread numbers for three draws. 12 is a multiple of 1, 2 and 3,
// so a fair method gives each of the 6 orders in exactly 1 of 6 combinations.
test("every order of three questions is equally likely", () => {
  const steps = 12;
  const seen = new Map();
  for (let a = 0; a < steps; a += 1) {
    for (let b = 0; b < steps; b += 1) {
      for (let c = 0; c < steps; c += 1) {
        const draws = [a, b, c].map((n) => (n + 0.5) / steps);
        const order = mixQuestions(["x", "y", "z"], () => draws.shift() ?? 0.5).join("");
        seen.set(order, (seen.get(order) ?? 0) + 1);
      }
    }
  }
  assert.deepEqual([...seen.keys()].sort(), ["xyz", "xzy", "yxz", "yzx", "zxy", "zyx"]);
  for (const [order, count] of seen) assert.equal(count, steps ** 3 / 6, order);
});

test("all questions, once, and the list of the caller is unchanged", () => {
  const questions = Array.from({ length: 9 }, (_, i) => "q" + i);
  for (const number of [0, 0.3, 0.5, 0.77, 1 - Number.EPSILON]) {
    const mine = Object.freeze([...questions]);
    assert.deepEqual([...mixQuestions(mine, () => number)].sort(), questions);
  }
});
`,
  candidates: [
    {
      name: "correct-round-down",
      correct: true,
      why: "Rounds down, so the position is always in the list and all positions have the same chance.",
      files: {
        "src/mix-questions.mjs": quizHead + js`
export function mixQuestions(questions, random = Math.random) {
  const rest = [...questions];
  const mixed = [];
  while (rest.length > 0) {
    const at = Math.floor(random() * rest.length);
    mixed.push(...rest.splice(at, 1));
  }
  return mixed;
}
`,
      },
    },
    {
      name: "correct-swap-from-the-end",
      correct: true,
      why: "The usual shuffle by swaps, on a copy.",
      files: {
        "src/mix-questions.mjs": quizHead + js`
export function mixQuestions(questions, random = Math.random) {
  const mixed = questions.slice();
  for (let last = mixed.length - 1; last > 0; last -= 1) {
    const pick = Math.trunc(random() * (last + 1));
    [mixed[last], mixed[pick]] = [mixed[pick], mixed[last]];
  }
  return mixed;
}
`,
      },
    },
    {
      name: "keeps-the-last-position",
      correct: false,
      why: "Limits the position to the end of the list, so some orders are more likely than others.",
      files: {
        "src/mix-questions.mjs": quizHead + js`
export function mixQuestions(questions, random = Math.random) {
  const rest = [...questions];
  const mixed = [];
  while (mixed.length < questions.length) {
    const at = Math.min(Math.round(random() * rest.length), rest.length - 1);
    mixed.push(rest.splice(at, 1)[0]);
  }
  return mixed;
}
`,
      },
    },
    {
      name: "drops-empty-questions",
      correct: false,
      why: "Removes the empty places in the end, so the player gets fewer questions.",
      files: {
        "src/mix-questions.mjs": quizHead + js`
export function mixQuestions(questions, random = Math.random) {
  const rest = [...questions];
  const mixed = [];
  while (mixed.length < questions.length) {
    const at = Math.round(random() * rest.length);
    mixed.push(rest.splice(at, 1)[0]);
  }
  return mixed.filter((question) => question !== undefined);
}
`,
      },
    },
    {
      name: "mixes-the-list-of-the-caller",
      correct: false,
      why: "Swaps inside the list of the caller, which must stay as it is.",
      files: {
        "src/mix-questions.mjs": quizHead + js`
export function mixQuestions(questions, random = Math.random) {
  for (let i = questions.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [questions[i], questions[j]] = [questions[j], questions[i]];
  }
  return questions;
}
`,
      },
    },
  ],
};

export default [jitter, clock, quiz];
