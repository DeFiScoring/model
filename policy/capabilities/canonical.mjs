// Canonical JSON, digests and strict shape checks shared by the DSI security
// modules. Keys sort by UTF-16 code unit, never by locale, so a digest does not
// depend on the host's language settings.
import { createHash } from 'node:crypto';

export const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

export function canonicalJson(v) {
  if (v === null || typeof v === 'boolean') return String(v);
  if (typeof v === 'string') return JSON.stringify(v);
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) throw new TypeError('canonical: non-finite number');
    return JSON.stringify(v);
  }
  // Array.from visits holes, which .map would skip and render as "[,1]".
  if (Array.isArray(v)) return `[${Array.from(v, canonicalJson).join(',')}]`;
  if (isObject(v)) {
    return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canonicalJson(v[k])}`).join(',')}}`;
  }
  throw new TypeError(`canonical: unsupported ${typeof v}`);
}

export const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');
export const digestOf = (v) => `sha256:${sha256(canonicalJson(v))}`;
export const digestBytes = (b) => `sha256:${sha256(b)}`;

export const DIGEST = /^sha256:[0-9a-f]{64}$/;
export const REVISION = /^[0-9a-f]{40}$/;
export const ID = /^[a-z0-9][a-z0-9._:-]{0,127}$/;

// True when `o` is a plain object with exactly the listed own keys.
export function hasExactKeys(o, keys) {
  if (!isObject(o)) return false;
  const own = Reflect.ownKeys(o);
  return own.length === keys.length && keys.every((k) => Object.hasOwn(o, k));
}
export const isCount = (n) => Number.isSafeInteger(n) && n >= 0;
