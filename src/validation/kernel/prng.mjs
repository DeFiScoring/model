// Seeded generator (SplitMix64). The stream depends only on the seed string, so
// a case or a trial can be regenerated alone and in any order.
import { sha256Hex } from "./canonical.mjs";
const M = (1n << 64n) - 1n;

export function rng(seed) {
  let s = BigInt(`0x${sha256Hex(`dsi-prng/1:${seed}`).slice(0, 16)}`);
  const next = () => {
    s = (s + 0x9e3779b97f4a7c15n) & M;
    let z = s;
    z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & M;
    z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & M;
    return z ^ (z >> 31n);
  };
  /** Uniform BigInt in [lo, hi], by rejection (no modulo bias). */
  const big = (lo, hi) => {
    lo = BigInt(lo); hi = BigInt(hi);
    if (hi < lo) throw new RangeError("empty range");
    const span = hi - lo + 1n;
    if (span > M + 1n) throw new RangeError("range too wide");
    const limit = (M + 1n) - ((M + 1n) % span);
    let x; do { x = next(); } while (x >= limit);
    return lo + (x % span);
  };
  const int = (lo, hi) => Number(big(lo, hi));
  const pick = (xs) => { if (!xs.length) throw new RangeError("pick from empty"); return xs[int(0, xs.length - 1)]; };
  const shuffle = (xs) => { const a = [...xs]; for (let i = a.length - 1; i > 0; i--) { const j = int(0, i); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const unit = () => Number(next() >> 11n) / 2 ** 53;
  return { next, big, int, pick, shuffle, unit };
}
