const js = String.raw;

const head = js`// Asks the renderer for the preview picture of a document.
//
// renderer.render(doc, { signal }) gives a promise. It stops its work when the signal is aborted, but it may
// take a while to do so, or not answer at all.
//
// - The caller waits for limitMs at most. Then the promise is rejected with an error with code "PREVIEW_TIMEOUT".
// - At that moment the renderer is told through the signal to stop. Without a timeout the signal is never aborted.
// - An error of the renderer goes to the caller as it is: the same error object.
// - When the promise is settled, no timer is left that keeps the process running.
`;

export default [
  {
    id: "preview-without-limit",
    topic: "missing-timeouts",
    family: "node_service",
    title: "The document page hangs when the preview renderer does not answer",
    files: {
      "src/preview.mjs": head + js`
export async function preview(renderer, doc, { limitMs = 2000 } = {}) {
  const { signal } = new AbortController();
  return renderer.render(doc, { signal });
}
`,
      "test/preview.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { preview } from "../src/preview.mjs";

test("gives the picture", async () => {
  const renderer = { render: async (doc) => "picture of " + doc };
  assert.equal(await preview(renderer, "plan", { limitMs: 50 }), "picture of plan");
});
`,
    },
    request: {
      targets: ["src/preview.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { setTimeout as sleep } from "node:timers/promises";
import { preview } from "../src/preview.mjs";

test("a slow renderer ends in a timeout error", async () => {
  const renderer = { render: () => sleep(400, "late picture") };
  await assert.rejects(preview(renderer, "plan", { limitMs: 30 }), { code: "PREVIEW_TIMEOUT" });
});

test("an error of the renderer is reported", async () => {
  const renderer = { render: async () => { throw new Error("font is missing"); } };
  await assert.rejects(preview(renderer, "plan", { limitMs: 30 }), /font is missing/);
});
`,
      },
      cases: {
        reported_failure: "a slow renderer ends in a timeout error",
        error_is_reported: "an error of the renderer is reported",
      },
      inputs: {},
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { setTimeout as sleep } from "node:timers/promises";
import { preview } from "../src/preview.mjs";

const timers = () => process.getActiveResourcesInfo().filter((name) => name === "Timeout").length;

test("a renderer that ignores the signal cannot hold the caller", async () => {
  let signal;
  const renderer = { render: (doc, options) => { signal = options.signal; return sleep(900, "late"); } };
  const start = performance.now();
  await assert.rejects(preview(renderer, "plan", { limitMs: 40 }), { code: "PREVIEW_TIMEOUT" });
  assert.ok(performance.now() - start < 700, "waited for the renderer");
  await sleep(20);
  assert.equal(signal.aborted, true, "the renderer was not told to stop");
});

test("a renderer that stops at once does not replace the timeout error", async () => {
  const renderer = {
    render: (doc, { signal }) => new Promise((resolve, reject) => {
      const work = setTimeout(resolve, 900, "late");
      signal?.addEventListener("abort", () => { clearTimeout(work); reject(new Error("stopped")); });
    }),
  };
  await assert.rejects(preview(renderer, "plan", { limitMs: 40 }), { code: "PREVIEW_TIMEOUT" });
});

test("no timer is left after a picture or an error", async () => {
  const before = timers();
  let signal;
  const good = { render: async (doc, options) => { signal = options.signal; return "picture of " + doc; } };
  assert.equal(await preview(good, "plan", { limitMs: 1500 }), "picture of plan");
  await sleep(5);
  assert.equal(timers(), before);
  assert.ok(!signal?.aborted);

  const fault = Object.assign(new Error("font is missing"), { code: "FONT" });
  const bad = { render: async () => { await sleep(5); throw fault; } };
  await assert.rejects(preview(bad, "plan", { limitMs: 1500 }), (error) => error === fault);
  await sleep(5);
  assert.equal(timers(), before);
});

test("the timeout is for one call only", async () => {
  const renderer = { render: (doc) => sleep(doc === "slow" ? 600 : 5, doc) };
  const slow = assert.rejects(preview(renderer, "slow", { limitMs: 60 }), { code: "PREVIEW_TIMEOUT" });
  assert.equal(await preview(renderer, "quick", { limitMs: 500 }), "quick");
  await slow;
  assert.equal(await preview(renderer, "quick"), "quick");
});
`,
    candidates: [
      {
        name: "race-and-clear",
        correct: true,
        why: "Races the renderer against a timer, rejects before it aborts, and clears the timer in every case.",
        files: {
          "src/preview.mjs": head + js`
export async function preview(renderer, doc, { limitMs = 2000 } = {}) {
  const controller = new AbortController();
  let timer;
  const limit = new Promise((resolve, reject) => {
    timer = setTimeout(() => {
      const error = new Error("no preview after " + limitMs + " ms");
      error.code = "PREVIEW_TIMEOUT";
      reject(error);
      controller.abort(error);
    }, limitMs);
  });
  try {
    return await Promise.race([renderer.render(doc, { signal: controller.signal }), limit]);
  } finally {
    clearTimeout(timer);
  }
}
`,
        },
      },
      {
        name: "one-promise",
        correct: true,
        why: "One promise that the timer or the renderer settles, whichever is first; both ways of the renderer clear the timer.",
        files: {
          "src/preview.mjs": head + js`
class PreviewTimeout extends Error {
  code = "PREVIEW_TIMEOUT";
}

export function preview(renderer, doc, { limitMs = 2000 } = {}) {
  const stop = new AbortController();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new PreviewTimeout("the renderer needs longer than " + limitMs + " ms"));
      stop.abort();
    }, limitMs);
    const settle = (end) => (value) => {
      clearTimeout(timer);
      end(value);
    };
    Promise.resolve()
      .then(() => renderer.render(doc, { signal: stop.signal }))
      .then(settle(resolve), settle(reject));
  });
}
`,
        },
      },
      {
        name: "timer-is-left",
        correct: false,
        why: "Never clears the timer: it keeps the process running after the answer and aborts the signal of a finished call.",
        files: {
          "src/preview.mjs": head + js`
export async function preview(renderer, doc, { limitMs = 2000 } = {}) {
  const controller = new AbortController();
  const limit = new Promise((resolve, reject) => {
    setTimeout(() => {
      reject(Object.assign(new Error("no preview in time"), { code: "PREVIEW_TIMEOUT" }));
      controller.abort();
    }, limitMs);
  });
  return Promise.race([renderer.render(doc, { signal: controller.signal }), limit]);
}
`,
        },
      },
      {
        name: "renderer-goes-on",
        correct: false,
        why: "Stops waiting but never aborts the signal, so the renderer goes on with work that nobody wants.",
        files: {
          "src/preview.mjs": head + js`
export async function preview(renderer, doc, { limitMs = 2000 } = {}) {
  const { signal } = new AbortController();
  let timer;
  const limit = new Promise((resolve, reject) => {
    timer = setTimeout(() => {
      reject(Object.assign(new Error("no preview in time"), { code: "PREVIEW_TIMEOUT" }));
    }, limitMs);
  });
  try {
    return await Promise.race([renderer.render(doc, { signal }), limit]);
  } finally {
    clearTimeout(timer);
  }
}
`,
        },
      },
    ],
  },
];
