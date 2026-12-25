// Small shape checks for values that have no shared contract.
export const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
export const DIGEST = /^[0-9a-f]{64}$/;
export const REVISION = /^[0-9a-f]{40}$/;
export const ID = /^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$/;
export const isId = (v) => typeof v === 'string' && v.length <= 128 && ID.test(v);
export const isCount = (n) => Number.isSafeInteger(n) && n >= 0;

/** True when `o` is a plain object with exactly the listed own keys. */
export function hasExactKeys(o, keys) {
  if (!isObject(o)) return false;
  const own = Reflect.ownKeys(o);
  return own.length === keys.length && keys.every((k) => Object.hasOwn(o, k));
}
