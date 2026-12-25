// Location and spread estimators. Levels are exact integers; deviations are
// whole parts per million. Only +, -, *, / and sqrt are used, so results do not
// depend on the platform.
export const ESTIMATORS = Object.freeze(["mad", "iqr", "std", "ewma", "fixed"]);
const order = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const sorted = (xs) => [...xs].sort(order);

/** Middle value, or the mean of the middle two. Works on numbers and on BigInt. */
export function median(xs) {
  if (!xs.length) return null;
  const s = sorted(xs), m = s.length >> 1;
  if (s.length % 2) return s[m];
  return typeof s[m] === "bigint" ? (s[m - 1] + s[m]) / 2n : (s[m - 1] + s[m]) / 2;
}
/** Usual level of earlier readings (BigInt, oldest first). */
export function center(ns, estimator) {
  if (estimator === "std") return ns.reduce((a, b) => a + b, 0n) / BigInt(ns.length);
  if (estimator === "ewma") return ns.reduce((a, b) => (a * 7n + b * 3n) / 10n);
  return median(ns);
}
/** Spread of deviations around zero, scaled to match a standard deviation for normal data. */
export function spread(devs, estimator) {
  if (!devs.length) return 0;
  if (estimator === "std" || estimator === "ewma") return Math.sqrt(devs.reduce((a, d) => a + d * d, 0) / devs.length);
  if (estimator === "iqr") { const s = sorted(devs), q = (p) => s[Math.min(s.length - 1, Math.floor(p * s.length))]; return 0.7413 * (q(0.75) - q(0.25)); }
  return 1.4826 * median(devs.map(Math.abs));
}
/** Most common value; the smallest wins a tie. Null when empty. */
export function mode(xs) {
  const n = new Map();
  for (const x of sorted(xs)) n.set(x, (n.get(x) ?? 0) + 1);
  let best = null;
  for (const [x, c] of n) if (best === null || c > n.get(best)) best = x;
  return best;
}
