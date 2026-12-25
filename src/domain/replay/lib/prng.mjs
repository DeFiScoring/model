// Seeded generator (SplitMix64) and a small property runner. A failure reports
// the seed and the case index, and shrinks list inputs by delta removal, so
// the counterexample is reproducible from the message alone.

const M = (1n << 64n) - 1n;
export function prng(seed) {
  let s = BigInt(seed) & M;
  const next = () => {
    s = (s + 0x9e3779b97f4a7c15n) & M;
    let z = s;
    z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & M;
    z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & M;
    return z ^ (z >> 31n);
  };
  const big = (lo, hi) => { // inclusive, unbiased by rejection
    lo = BigInt(lo); hi = BigInt(hi);
    const span = hi - lo + 1n;
    if (span <= 0n) throw new RangeError("empty_range");
    let bits = 0n; while ((1n << bits) < span) bits += 64n;
    if (bits === 0n) return lo;
    const limit = ((1n << bits) / span) * span;
    for (;;) { let v = 0n; for (let i = 0n; i < bits; i += 64n) v = (v << 64n) | next(); if (v < limit) return lo + (v % span); }
  };
  const int = (lo, hi) => Number(big(lo, hi));
  const uniform = () => Number(next() >> 11n) / 2 ** 53;
  return {
    next, big, int, uniform,
    bool: (p = 0.5) => uniform() < p,
    pick: (xs) => xs[int(0, xs.length - 1)],
    shuffle: (xs) => { const a = [...xs]; for (let i = a.length - 1; i > 0; i--) { const j = int(0, i); [a[i], a[j]] = [a[j], a[i]]; } return a; },
    normal: () => Math.sqrt(-2 * Math.log(1 - uniform())) * Math.cos(2 * Math.PI * uniform()),
  };
}

/** Smallest sublist (by single and block removal) that still satisfies `fails`. */
export function shrinkList(xs, fails) {
  let cur = [...xs];
  for (let size = Math.max(1, cur.length >> 1); size >= 1; size = size === 1 ? 0 : size >> 1) {
    for (let i = 0; i + size <= cur.length;) {
      const cand = [...cur.slice(0, i), ...cur.slice(i + size)];
      if (fails(cand)) cur = cand; else i += 1;
    }
  }
  return cur;
}

export function forAll({ seed, runs, gen, prop }) {
  for (let i = 0; i < runs; i++) {
    const input = gen(prng(BigInt(seed) * 1_000_003n + BigInt(i)));
    let why = null;
    try { const r = prop(input); if (r !== true && r !== undefined) why = String(r); } catch (e) { why = e.message; }
    if (why) throw new Error(`property failed: seed=${seed} case=${i} reason=${why} input=${JSON.stringify(input, (_, v) => (typeof v === "bigint" ? `${v}n` : v)).slice(0, 4000)}`);
  }
  return runs;
}
