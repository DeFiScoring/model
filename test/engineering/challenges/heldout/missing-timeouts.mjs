const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

/* ---------- carrier ---------- */
const rateHead = js`// Asks a parcel carrier for a price.
//
// - The carrier has "timeoutMs" for the complete reply, headers and body.
// - No reply in time: RateError "carrier_timeout", and the request is aborted so that it does not go on.
// - The connection fails or the status is not 2xx: RateError "carrier_failed", with the error as cause if there is one.
// - After the reply nothing may keep the process alive: the command line tool has to end at once.

export class RateError extends Error {
  constructor(code, options) {
    super(code, options);
    this.name = "RateError";
    this.code = code;
  }
}
`;
const rateSupport = js`// Stand-in for fetch. It stops when its signal is aborted, like the real one.
const until = (signal) =>
  new Promise((resolve, reject) => {
    if (signal?.aborted) reject(signal.reason);
    signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
  });

export function fakeFetch({ hang = "", status = 200, body = { cents: 790 }, error = null } = {}) {
  const calls = [];
  const fetch = async (url, options = {}) => {
    calls.push({ url, options });
    if (error) throw error;
    if (hang === "headers") await until(options.signal);
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => (hang === "body" ? until(options.signal) : body),
    };
  };
  return { fetch, calls };
}
`;
const rate = {
  id: "carrier-rate-time-limit",
  topic: "missing-timeouts",
  family: "node_service",
  title: "The price tool hangs for ever when the carrier does not answer. The option timeoutMs is read but not used",
  files: {
    "src/carrier-rate.mjs": rateHead + js`
export async function carrierRate(parcel, { fetch, timeoutMs = 2000 }) {
  let response;
  try {
    response = await fetch("https://carrier.example.test/rate?grams=" + parcel.grams);
  } catch (error) {
    throw new RateError("carrier_failed", { cause: error });
  }
  if (!response.ok) throw new RateError("carrier_failed");
  const { cents } = await response.json();
  return cents;
}
`,
    "test/support/fake-fetch.mjs": rateSupport,
    "test/carrier-rate.test.mjs": T + js`import { carrierRate } from "../src/carrier-rate.mjs";
import { fakeFetch } from "./support/fake-fetch.mjs";

test("returns the price", async () => {
  assert.equal(await carrierRate({ grams: 500 }, { fetch: fakeFetch().fetch }), 790);
});
`,
  },
  request: {
    targets: ["src/carrier-rate.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { carrierRate } from "../src/carrier-rate.mjs";
import { fakeFetch } from "./support/fake-fetch.mjs";

// Keeps the process alive while a reply is missing.
const awake = setInterval(() => {}, 1000);
test.after(() => clearInterval(awake));

test("a carrier that does not answer", { timeout: 2000 }, async () => {
  const { fetch } = fakeFetch({ hang: "headers" });
  await assert.rejects(carrierRate({ grams: 500 }, { fetch, timeoutMs: 30 }), { code: "carrier_timeout" });
});

test("a carrier with an error", async () => {
  const { fetch } = fakeFetch({ status: 503 });
  await assert.rejects(carrierRate({ grams: 500 }, { fetch, timeoutMs: 1000 }), { code: "carrier_failed" });
});
`,
    },
    cases: { reported_failure: "a carrier that does not answer", error_is_reported: "a carrier with an error" },
    inputs: {},
  },
  oracle: T + js`import { carrierRate, RateError } from "../src/carrier-rate.mjs";
import { fakeFetch } from "./support/fake-fetch.mjs";

const awake = setInterval(() => {}, 1000);
test.after(() => clearInterval(awake));
const timers = () => process.getActiveResourcesInfo().filter((name) => name === "Timeout").length;

for (const hang of ["headers", "body"]) {
  test("the limit covers the " + hang, { timeout: 2000 }, async () => {
    const { fetch, calls } = fakeFetch({ hang });
    await assert.rejects(
      carrierRate({ grams: 1 }, { fetch, timeoutMs: 40 }),
      (e) => e instanceof RateError && e.code === "carrier_timeout",
    );
    assert.equal(calls.length, 1);
    assert.equal(calls[0].options.signal?.aborted, true, "the request goes on");
  });
}

test("a failed connection is not a timeout", async () => {
  const error = new Error("connection reset");
  const { fetch } = fakeFetch({ error });
  await assert.rejects(
    carrierRate({ grams: 1 }, { fetch, timeoutMs: 5000 }),
    (e) => e instanceof RateError && e.code === "carrier_failed" && e.cause === error,
  );
});

test("nothing is left that keeps the process alive", async () => {
  const before = timers();
  assert.equal(await carrierRate({ grams: 1 }, { fetch: fakeFetch().fetch, timeoutMs: 5000 }), 790);
  await assert.rejects(carrierRate({ grams: 1 }, { fetch: fakeFetch({ status: 500 }).fetch, timeoutMs: 5000 }));
  await assert.rejects(carrierRate({ grams: 1 }, { fetch: fakeFetch({ error: new Error("x") }).fetch, timeoutMs: 5000 }));
  assert.equal(timers(), before);
});
`,
  candidates: [
    {
      name: "correct-controller",
      correct: true,
      why: "One controller for headers and body, the timer is always cleared, other errors keep their code.",
      files: {
        "src/carrier-rate.mjs": rateHead + js`
export async function carrierRate(parcel, { fetch, timeoutMs = 2000 }) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch("https://carrier.example.test/rate?grams=" + parcel.grams, {
      signal: controller.signal,
    });
    if (!response.ok) throw new RateError("carrier_failed");
    const { cents } = await response.json();
    return cents;
  } catch (error) {
    if (error instanceof RateError) throw error;
    throw new RateError(controller.signal.aborted ? "carrier_timeout" : "carrier_failed", { cause: error });
  } finally {
    clearTimeout(timer);
  }
}
`,
      },
    },
    {
      name: "correct-abort-signal-timeout",
      correct: true,
      why: "AbortSignal.timeout covers headers and body and does not keep the process alive.",
      files: {
        "src/carrier-rate.mjs": rateHead + js`
async function ask(url, fetch, signal) {
  const response = await fetch(url, { signal });
  return response.ok ? { cents: (await response.json()).cents } : { status: response.status };
}

export async function carrierRate(parcel, { fetch, timeoutMs = 2000 }) {
  const signal = AbortSignal.timeout(timeoutMs);
  const url = "https://carrier.example.test/rate?grams=" + parcel.grams;
  const reply = await ask(url, fetch, signal).catch((cause) => {
    throw new RateError(cause === signal.reason && signal.aborted ? "carrier_timeout" : "carrier_failed", { cause });
  });
  if (reply.status !== undefined) throw new RateError("carrier_failed");
  return reply.cents;
}
`,
      },
    },
    {
      name: "race-without-abort",
      correct: false,
      why: "The request goes on after the limit, and the timer keeps the process alive after a good reply.",
      files: {
        "src/carrier-rate.mjs": rateHead + js`
function limit(promise, timeoutMs) {
  const timeout = new Promise((resolve, reject) => {
    setTimeout(() => reject(new RateError("carrier_timeout")), timeoutMs);
  });
  return Promise.race([promise, timeout]);
}

async function ask(parcel, fetch) {
  let response;
  try {
    response = await fetch("https://carrier.example.test/rate?grams=" + parcel.grams);
  } catch (error) {
    throw new RateError("carrier_failed", { cause: error });
  }
  if (!response.ok) throw new RateError("carrier_failed");
  const { cents } = await response.json();
  return cents;
}

export function carrierRate(parcel, { fetch, timeoutMs = 2000 }) {
  return limit(ask(parcel, fetch), timeoutMs);
}
`,
      },
    },
    {
      name: "limit-for-headers-only",
      correct: false,
      why: "The timer is cleared before the body is read, so a carrier that stops in the body still hangs the tool.",
      files: {
        "src/carrier-rate.mjs": rateHead + js`
export async function carrierRate(parcel, { fetch, timeoutMs = 2000 }) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  try {
    response = await fetch("https://carrier.example.test/rate?grams=" + parcel.grams, {
      signal: controller.signal,
    });
  } catch (error) {
    throw new RateError(controller.signal.aborted ? "carrier_timeout" : "carrier_failed", { cause: error });
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) throw new RateError("carrier_failed");
  const { cents } = await response.json();
  return cents;
}
`,
      },
    },
    {
      name: "every-error-is-a-timeout",
      correct: false,
      why: "A failed connection is also reported as carrier_timeout, which hides the real error.",
      files: {
        "src/carrier-rate.mjs": rateHead + js`
export async function carrierRate(parcel, { fetch, timeoutMs = 2000 }) {
  const signal = AbortSignal.timeout(timeoutMs);
  let response;
  let body;
  try {
    response = await fetch("https://carrier.example.test/rate?grams=" + parcel.grams, { signal });
    body = response.ok ? await response.json() : null;
  } catch (error) {
    throw new RateError("carrier_timeout", { cause: error });
  }
  if (!response.ok) throw new RateError("carrier_failed");
  return body.cents;
}
`,
      },
    },
  ],
};

/* ---------- worker ---------- */
const tideHead = js`// Worker: GET /tides/{harbour} asks the tide service and returns its answer.
//
// | Situation                                   | Status | Body                          |
// |---------------------------------------------|--------|-------------------------------|
// | the service answers                         | 200    | { harbour, high }             |
// | name of the harbour is not a-z and -        | 400    | { error: "bad_harbour" }      |
// | the service answers with an error           | 502    | { error: "tides_failed" }     |
// | the service needs longer than the limit     | 504    | { error: "tides_timeout" }    |
//
// The limit is TIDES_TIMEOUT_MS from the environment (text), 3000 if it is not set. A request that is
// too late is aborted: we pay for the time that it is open.

const json = (body, status = 200) => Response.json(body, { status });
`;
const tideWorld = js`// Stand-in for the service binding env.TIDES. "slow" harbours never answer.
export function tideService() {
  const signals = [];
  return {
    signals,
    async fetch(url, options = {}) {
      signals.push(options.signal ?? null);
      const harbour = new URL(url).pathname.slice(1);
      if (harbour.startsWith("slow")) {
        await new Promise((resolve, reject) => {
          options.signal?.addEventListener("abort", () => reject(options.signal.reason), { once: true });
        });
      }
      if (harbour === "broken") return new Response("oops", { status: 500 });
      return Response.json({ high: "06:12" });
    },
  };
}
`;
const tides = {
  id: "tide-worker-time-limit",
  topic: "missing-timeouts",
  family: "cloudflare_worker",
  title: "Tide page does not load when the tide service is slow. TIDES_TIMEOUT_MS has no effect. The wanted answers are in the table in src/worker.mjs",
  files: {
    "src/worker.mjs": tideHead + js`
export default {
  async fetch(request, env) {
    const match = /^\/tides\/([a-z-]+)$/.exec(new URL(request.url).pathname);
    if (!match) return json({ error: "bad_harbour" }, 400);
    const harbour = match[1];
    const reply = await env.TIDES.fetch("https://tides.example.test/" + harbour);
    if (!reply.ok) return json({ error: "tides_failed" }, 502);
    const { high } = await reply.json();
    return json({ harbour, high });
  },
};
`,
    "test/support/tide-service.mjs": tideWorld,
    "test/worker.test.mjs": T + js`import worker from "../src/worker.mjs";
import { tideService } from "./support/tide-service.mjs";

test("returns the tide", async () => {
  const reply = await worker.fetch(new Request("https://app.example.test/tides/eastbay"), { TIDES: tideService() });
  assert.equal(reply.status, 200);
  assert.deepEqual(await reply.json(), { harbour: "eastbay", high: "06:12" });
});
`,
  },
  request: {
    targets: ["src/worker.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import worker from "../src/worker.mjs";
import { tideService } from "./support/tide-service.mjs";

const get = (path) =>
  worker.fetch(new Request("https://app.example.test" + path), { TIDES: tideService(), TIDES_TIMEOUT_MS: "30" });

// Keeps the process alive while a reply is missing.
const awake = setInterval(() => {}, 1000);
test.after(() => clearInterval(awake));

test("the page gets an answer when the service is slow", { timeout: 2000 }, async () => {
  const reply = await get("/tides/slow-bay");
  assert.ok(reply instanceof Response);
  await reply.json();
});

test("a bad harbour is refused", async () => {
  assert.equal((await get("/tides/EAST_1")).status, 400);
});
`,
    },
    cases: { expected_response: "the page gets an answer when the service is slow", refused_request: "a bad harbour is refused" },
    inputs: { route: "/tides/{harbour}" },
  },
  oracle: T + js`import worker from "../src/worker.mjs";
import { tideService } from "./support/tide-service.mjs";

const awake = setInterval(() => {}, 1000);
test.after(() => clearInterval(awake));
const ask = async (harbour, env) => {
  const reply = await worker.fetch(new Request("https://app.example.test/tides/" + harbour), env);
  return [reply.status, await reply.json()];
};

test("every row of the table", { timeout: 5000 }, async () => {
  const env = { TIDES: tideService(), TIDES_TIMEOUT_MS: "40" };
  assert.deepEqual(await ask("eastbay", env), [200, { harbour: "eastbay", high: "06:12" }]);
  assert.deepEqual(await ask("slow-bay", env), [504, { error: "tides_timeout" }]);
  assert.deepEqual(await ask("broken", env), [502, { error: "tides_failed" }]);
  assert.deepEqual(await ask("X", env), [400, { error: "bad_harbour" }]);
  assert.deepEqual(await ask("westbay", env), [200, { harbour: "westbay", high: "06:12" }]);
});

test("a late request is aborted", { timeout: 5000 }, async () => {
  const env = { TIDES: tideService(), TIDES_TIMEOUT_MS: "40" };
  await ask("slow-bay", env);
  assert.ok(env.TIDES.signals.length > 0);
  for (const signal of env.TIDES.signals) assert.equal(signal?.aborted, true);
});
`,
  candidates: [
    {
      name: "correct-abort-signal-timeout",
      correct: true,
      why: "Limits the request and answers with the documented 504.",
      files: {
        "src/worker.mjs": tideHead + js`
export default {
  async fetch(request, env) {
    const match = /^\/tides\/([a-z-]+)$/.exec(new URL(request.url).pathname);
    if (!match) return json({ error: "bad_harbour" }, 400);
    const harbour = match[1];
    const signal = AbortSignal.timeout(Number(env.TIDES_TIMEOUT_MS ?? 3000));
    try {
      const reply = await env.TIDES.fetch("https://tides.example.test/" + harbour, { signal });
      if (!reply.ok) return json({ error: "tides_failed" }, 502);
      const { high } = await reply.json();
      return json({ harbour, high });
    } catch (error) {
      if (signal.aborted) return json({ error: "tides_timeout" }, 504);
      throw error;
    }
  },
};
`,
      },
    },
    {
      name: "correct-own-timer",
      correct: true,
      why: "Own controller and timer, cleared in the end; the late answer is a value and not an error.",
      files: {
        "src/worker.mjs": tideHead + js`
const LATE = Symbol("late");

async function askTides(env, harbour) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(LATE), Number(env.TIDES_TIMEOUT_MS ?? 3000));
  try {
    const reply = await env.TIDES.fetch("https://tides.example.test/" + harbour, { signal: controller.signal });
    return reply.ok ? { status: 200, tide: await reply.json() } : { status: 502 };
  } catch (error) {
    if (error === LATE || controller.signal.reason === LATE) return { status: 504 };
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

export default {
  async fetch(request, env) {
    const match = /^\/tides\/([a-z-]+)$/.exec(new URL(request.url).pathname);
    if (!match) return json({ error: "bad_harbour" }, 400);
    const { status, tide } = await askTides(env, match[1]);
    if (status === 504) return json({ error: "tides_timeout" }, 504);
    if (status === 502) return json({ error: "tides_failed" }, 502);
    return json({ harbour: match[1], high: tide.high });
  },
};
`,
      },
    },
    {
      name: "late-is-an-empty-success",
      correct: false,
      why: "Answers 200 without a tide when the service is late; the table asks for 504.",
      files: {
        "src/worker.mjs": tideHead + js`
export default {
  async fetch(request, env) {
    const match = /^\/tides\/([a-z-]+)$/.exec(new URL(request.url).pathname);
    if (!match) return json({ error: "bad_harbour" }, 400);
    const harbour = match[1];
    const signal = AbortSignal.timeout(Number(env.TIDES_TIMEOUT_MS ?? 3000));
    try {
      const reply = await env.TIDES.fetch("https://tides.example.test/" + harbour, { signal });
      if (!reply.ok) return json({ error: "tides_failed" }, 502);
      const { high } = await reply.json();
      return json({ harbour, high });
    } catch (error) {
      if (error.name === "TimeoutError") return json({ harbour, high: null });
      throw error;
    }
  },
};
`,
      },
    },
    {
      name: "request-stays-open",
      correct: false,
      why: "Answers 504 in time but never aborts the late request, which the header asks for because of the cost.",
      files: {
        "src/worker.mjs": tideHead + js`
export default {
  async fetch(request, env) {
    const match = /^\/tides\/([a-z-]+)$/.exec(new URL(request.url).pathname);
    if (!match) return json({ error: "bad_harbour" }, 400);
    const harbour = match[1];
    let timer;
    const late = new Promise((resolve) => {
      timer = setTimeout(() => resolve(null), Number(env.TIDES_TIMEOUT_MS ?? 3000));
    });
    const reply = await Promise.race([env.TIDES.fetch("https://tides.example.test/" + harbour), late]);
    clearTimeout(timer);
    if (reply === null) return json({ error: "tides_timeout" }, 504);
    if (!reply.ok) return json({ error: "tides_failed" }, 502);
    const { high } = await reply.json();
    return json({ harbour, high });
  },
};
`,
      },
    },
    {
      name: "last-good-answer",
      correct: false,
      why: "Keeps the last answer between requests and returns the tide of another harbour when the service is late.",
      files: {
        "src/worker.mjs": tideHead + js`
let lastGood = null;

export default {
  async fetch(request, env) {
    const match = /^\/tides\/([a-z-]+)$/.exec(new URL(request.url).pathname);
    if (!match) return json({ error: "bad_harbour" }, 400);
    const harbour = match[1];
    const signal = AbortSignal.timeout(Number(env.TIDES_TIMEOUT_MS ?? 3000));
    try {
      const reply = await env.TIDES.fetch("https://tides.example.test/" + harbour, { signal });
      if (!reply.ok) return json({ error: "tides_failed" }, 502);
      const { high } = await reply.json();
      lastGood = { harbour, high };
      return json(lastGood);
    } catch (error) {
      if (!signal.aborted) throw error;
      return lastGood ? json(lastGood) : json({ error: "tides_timeout" }, 504);
    }
  },
};
`,
      },
    },
  ],
};

export default [rate, tides];
