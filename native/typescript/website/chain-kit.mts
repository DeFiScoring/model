// Puts recorded answers of a chain source before the website's own adapter kit and through its own interface.
// A question that has no recorded answer yet is listed in `unrecorded`. Python then asks the source and starts this again.
import { answer, type Handler, load, type Untyped } from "./jobs.mts";

const [kit, chain] = await Promise.all([load("test/chain-conformance.mjs"), load("worker/lib/chain/interface.js")]);

type Answers = Readonly<Record<string, Untyped>>;
const OFFERED = ["identifyNetwork", "getHead", "getBlock", "getLogs"];
/** The text of a question, with the names of its fields in order. */
const keyOf = (operation: string, request: Untyped): string =>
  JSON.stringify([operation, Object.fromEntries(Object.entries(request).sort(([a], [b]) => (a < b ? -1 : 1)))]);

function adapter(answers: Answers, unrecorded: Set<string>): Untyped {
  let attempts = 0;
  const ask = (operation: string) => async (request: Untyped) => {
    const key = keyOf(operation, request);
    if (!Object.hasOwn(answers, key)) {
      unrecorded.add(key);
      throw new Error("unrecorded");
    }
    const found = answers[key];
    if (found.error) throw new chain.ChainError(found.error.code, found.error.detail);
    return found;
  };
  return chain.defineAdapter({
    id: "dsi:replay",
    clock: () => 0,
    attemptId: () => `att_${++attempts}`,
    operations: Object.fromEntries(OFFERED.map((operation) => [operation, ask(operation)])),
  });
}

await answer(
  new Map<string, Handler>([
    [
      "kit",
      async ({ name, fixture, answers, failing }: Untyped) => {
        const unrecorded = new Set<string>();
        const checks = await kit.runConformance({
          name,
          fixture,
          adapter: adapter(answers, unrecorded),
          failing: failing ? adapter(failing, unrecorded) : null,
        });
        return { checks: checks.map((c: Untyped) => ({ name: c.name, ok: c.ok })), unrecorded: [...unrecorded] };
      },
    ],
    [
      "ask",
      async ({ questions, answers }: Untyped) => {
        const unrecorded = new Set<string>();
        const source = adapter(answers, unrecorded);
        const replies = [];
        for (const [operation, request] of questions) {
          const r = await source[operation](request);
          replies.push(r.ok ? { value: r.value, block: r.block } : { error: r.error });
        }
        return { replies, unrecorded: [...unrecorded] };
      },
    ],
  ]),
);
