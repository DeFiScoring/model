// Which sources are one origin? Copies must not count as independent support.
import { compare } from "../../lib/canonical.mjs";

/**
 * source ID -> name of its origin. Sources of one upstream group are one origin. So are sources with the same bytes,
 * whatever group somebody wrote down for them, and everything that such a copy connects.
 */
function originsOf(sources) {
  const up = new Map(), root = (x) => { while (up.has(x)) x = up.get(x); return x; }, first = new Map();
  for (const s of sources) {
    const a = root(s.upstream_group), b = root(first.get(s.digest) ?? s.upstream_group);
    first.set(s.digest, s.upstream_group);
    // The smaller name wins, so the order of the sources does not matter.
    if (a !== b) up.set(...(compare(a, b) < 0 ? [b, a] : [a, b]));
  }
  return new Map(sources.map((s) => [s.id, root(s.upstream_group)]));
}
/** The same groups, each named after one that the reader can see. A copy that is gone still connects its groups. */
export function visibleOrigins(sources, shown) {
  const all = originsOf(sources), name = new Map();
  for (const s of sources) if (shown.has(s.id)) { const o = all.get(s.id), had = name.get(o); if (had === undefined || compare(s.upstream_group, had) < 0) name.set(o, s.upstream_group); }
  return new Map([...shown.keys()].map((id) => [id, name.get(all.get(id))]));
}
