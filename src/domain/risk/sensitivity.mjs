// How an exact metric reacts to its parameters, one at a time and at the corners.
import { refusal } from "../replay/lib/refuse.mjs";
import { deepFreeze, compare } from "../replay/lib/canonical.mjs";
import * as R from "../replay/lib/rational.mjs";

/**
 * One-at-a-time and corner sensitivity of an exact metric.
 * ranges: { name: [low, base, high] } decimal strings; metric(values) -> decimal string or null.
 */
export function sensitivity(metric, ranges) {
  const names = Object.keys(ranges).sort(compare); if (!names.length || names.length > 10) throw new RangeError("one_to_ten_parameters");
  for (const n of names) { const [a, b, c] = ranges[n].map(R.parse); if (R.lt(b, a) || R.lt(c, b)) throw refusal(RangeError, "range_not_ordered", n); }
  const at = (over) => metric({ ...Object.fromEntries(names.map((n) => [n, ranges[n][1]])), ...over }), base = at({});
  const single = names.map((n) => { const low = at({ [n]: ranges[n][0] }), high = at({ [n]: ranges[n][2] }); return { parameter: n, at_low: low, at_high: high, swing: low === null || high === null ? null : R.toString(R.absr(R.sub(R.parse(high), R.parse(low)))) }; })
    .sort((a, b) => (a.swing === null ? -1 : b.swing === null ? 1 : R.cmp(R.parse(b.swing), R.parse(a.swing))) || compare(a.parameter, b.parameter));
  const corners = Array.from({ length: 2 ** names.length }, (_, m) => at(Object.fromEntries(names.map((n, i) => [n, ranges[n][(m >> i) & 1 ? 2 : 0]])))), known = corners.filter((c) => c !== null).map(R.parse);
  return deepFreeze({ base, single, corners: { evaluated: corners.length, undefined: corners.length - known.length, lowest: known.length ? R.toString(known.reduce(R.min)) : null, highest: known.length ? R.toString(known.reduce(R.max)) : null }, caution: "Corners bound the metric only where it is monotone in every parameter." });
}
