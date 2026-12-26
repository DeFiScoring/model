// Turns a refusal code into the next step. It never says how to get around a
// refusal, and it repeats nothing from the request.
import { readFileSync } from 'node:fs';

const { next } = JSON.parse(readFileSync(new URL('./denials.v1.json', import.meta.url), 'utf8'));
const BY_CODE = new Map(Object.entries(next).flatMap(([step, x]) => x.codes.map((c) => [c, step])));

export const denialCodes = () => [...BY_CODE.keys()];
/** An unknown code is not echoed: it can come from anywhere. */
export function explain(code) {
  const step = BY_CODE.get(code);
  return step ? { code, next: step, meaning: next[step].meaning, retry_same: next[step].retry_same } : { code: null, next: 'unknown_code', meaning: 'Not a code of the authority.', retry_same: false };
}
