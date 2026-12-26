// Finds overlapping paths without comparing every pair. The index proposes candidates, and the caller still checks each one.
const segments = (p) => p.split("/").filter(Boolean);

/** @param entries [[owner, path]] with an integer owner. Paths may name a file or a directory. */
export function scopeIndex(entries) {
  // exact: entries at a place. below: entries at that place or anywhere under it.
  const exact = new Map(), below = new Map(), add = (m, k, owner) => (m.get(k) ?? m.set(k, new Set()).get(k)).add(owner);
  for (const [owner, path] of entries) {
    const s = segments(path); let k = "";
    add(below, k, owner);
    for (const x of s) { k += `/${x}`; add(below, k, owner); }
    add(exact, k, owner);
  }
  return {
    /** Owners with a path that covers this one, or that this one covers. */
    near(path) {
      const out = new Set(); let k = "";
      for (const o of exact.get(k) ?? []) out.add(o);
      for (const x of segments(path)) { k += `/${x}`; for (const o of exact.get(k) ?? []) out.add(o); }
      for (const o of below.get(k) ?? []) out.add(o);
      return out;
    },
    /** Owners with a path at this place or under it. */
    inside(path) { const s = segments(path); return below.get(s.length ? `/${s.join("/")}` : "") ?? new Set(); },
  };
}

/** Pairs [i, j] with i < j whose paths can overlap, in the order of two nested loops. */
export function* overlappingPairs(lists) {
  const index = scopeIndex(lists.flatMap((l, i) => l.map((p) => [i, p])));
  for (let i = 0; i < lists.length; i++) {
    const near = new Set();
    for (const p of lists[i]) for (const j of index.near(p)) if (j > i) near.add(j);
    for (const j of [...near].sort((a, b) => a - b)) yield [i, j];
  }
}
