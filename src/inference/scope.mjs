/* Per-call side channel between the gateway and a provider (#10).
 *
 * The website runtime returns only text, finish reason and two token counts,
 * and it returns on cancellation before the provider has stopped. A provider
 * run through scoped() also reports, for its own call only: the typed failure,
 * timings, inert tool proposals, and a promise that settles when the backend
 * has really finished. */
import { AsyncLocalStorage } from "node:async_hooks";
const als = new AsyncLocalStorage();
export const newScope = (fields = {}) => ({ error: null, evidence: {}, work: null, dispatched: false, ...fields });
export const currentScope = () => als.getStore();
export const runInScope = (scope, fn) => als.run(scope, fn);
export const note = (fields) => { const s = als.getStore(); if (s) Object.assign(s.evidence, fields); };
/** Passes a piece of text on while the answer is still being written. The gateway decides whether anyone may see it. */
export const emit = (text) => { als.getStore()?.on_text?.(text); };

export function scoped(provider) {
  const p = {
    id: provider.id, locality: provider.locality,
    capabilities: (o) => provider.capabilities(o),
    generate(call, o) {
      const s = als.getStore();
      const work = Promise.resolve().then(() => provider.generate(call, o));
      if (s) {
        s.dispatched = true;
        s.work = work.then(() => {}, (e) => { if (e?.name === "InferenceError") s.error = e; });
        /* The runtime must not see the result before the side channel does. */
        return s.work.then(() => work);
      }
      return work;
    },
  };
  if (provider.endpoint !== undefined) p.endpoint = provider.endpoint;
  return p;
}
