// Independent reference for the health factor of an Aave-V3-style account.
//
// The rules were read from the contract source and written again from their
// arithmetic. No contract code is copied. The rounding differs by release:
//
//   v3.0 to v3.4  balances half up, both values down, threshold averaged and
//                 cut to a whole basis point, then two half-up steps
//   v3.5 to v3.7  collateral down, debt up, weighted sum not cut, one half-up
//                 step and one down
//
// Collateral whose threshold is zero is left out before v3.6 and counted from
// v3.6. That moves the total and the average, and in v3.6 not the health factor.
//
// Sources, read on 2026-12-24 (GenericLogic, WadRayMath, PercentageMath):
//   aave/aave-v3-core        782f51917056a53a2c228701058a6c3fb233684a
//   aave-dao/aave-v3-origin  v3.1.0 to v3.7.0, commits:
//     e627c742, 7c6023e6, 5431379f, d7a64127, 6138e1fd, 5a230ec8, cff15de6
export const WAD = 10n ** 18n, RAY = 10n ** 27n, BPS = 10_000n;
const LIMIT = 1n << 256n;
export const RELEASES = Object.freeze({ "v3.0": [false, false], "v3.1": [false, false], "v3.2": [false, false], "v3.3": [false, false], "v3.4": [false, false], "v3.5": [true, false], "v3.6": [true, true], "v3.7": [true, true] });

const word = (x) => { if (x < 0n || x >= LIMIT) throw new RangeError("uint256_overflow"); return x; };
const down = (a, b, d) => word(a * b) / d;
const up = (a, b, d) => (word(a * b) + d - 1n) / d;
const half = (a, b, d) => word(a * b + d / 2n) / d;

function check(legs) {
  if (!Array.isArray(legs)) throw new TypeError("legs");
  for (const l of legs) {
    if (!["collateral", "debt"].includes(l.side) || typeof l.scaled !== "bigint" || l.scaled < 0n || typeof l.index !== "bigint" || l.index < RAY) throw new TypeError("leg");
    if (!Number.isInteger(l.decimals) || l.decimals < 0 || l.decimals > 36) throw new TypeError("decimals");
    if (typeof l.price !== "bigint" || l.price <= 0n) throw new TypeError("price"); // a missing price is refused, never zero
    if (l.side === "collateral" && (!Number.isInteger(l.lt) || l.lt < 0 || l.lt > 10_000)) throw new TypeError("threshold");
  }
}

/** legs: { side, scaled, index, decimals, price, lt, enabled }. Integers as BigInt, lt in basis points. */
export function account(legs, release) {
  if (!Object.hasOwn(RELEASES, release)) throw new RangeError("unknown_release");
  check(legs);
  const [directed, countsZero] = RELEASES[release];
  let collateral = 0n, weighted = 0n, debt = 0n;
  for (const l of legs) {
    const unit = 10n ** BigInt(l.decimals);
    if (l.side === "debt") { const b = (directed ? up : half)(l.scaled, l.index, RAY); debt = word(debt + (directed ? up : down)(b, l.price, unit)); continue; }
    if (l.enabled === false || (l.lt === 0 && !countsZero)) continue;
    const v = down((directed ? down : half)(l.scaled, l.index, RAY), l.price, unit);
    collateral = word(collateral + v); weighted = word(weighted + v * BigInt(l.lt));
  }
  const average = collateral === 0n ? 0n : weighted / collateral;
  const hf = debt === 0n ? null : directed ? half(weighted, WAD, debt) / BPS : half(half(collateral, average, BPS), WAD, debt);
  return { collateral, debt, average, hf, liquidatable: hf !== null && hf < WAD };
}

/** The economics without rounding: weighted collateral and debt as fractions over one denominator. */
export function exact(legs) {
  check(legs);
  const top = Math.max(0, ...legs.map((l) => l.decimals)), scale = RAY * 10n ** BigInt(top);
  let weighted = 0n, debt = 0n;
  for (const l of legs) {
    const v = l.scaled * l.index * l.price * 10n ** BigInt(top - l.decimals);
    if (l.side === "debt") debt += v * BPS; else if (l.enabled !== false) weighted += v * BigInt(l.lt);
  }
  return { weighted, debt, scale: scale * BPS, liquidatable: weighted < debt };
}

/**
 * account(), but only from prices that were known and fresh at `at` (seconds).
 * price: { value, observed, known } or null. One unusable price withholds the
 * whole account, because leaving out a leg would flatter or damn it silently.
 */
export function assess(legs, release, { at, max_age_s }) {
  if (![at, max_age_s].every((x) => Number.isSafeInteger(x) && x >= 0)) throw new TypeError("time");
  const why = (p) => (!p ? "missing" : ![p.observed, p.known].every(Number.isSafeInteger) ? "untimed" : p.known < p.observed ? "known_before_observed" : p.known > at || p.observed > at ? "not_yet_known" : at - p.observed > max_age_s ? "stale" : null);
  const gaps = legs.flatMap((l, i) => { const reason = why(l.price); return reason ? [{ leg: i, reason }] : []; });
  return gaps.length ? { status: "withheld", gaps } : { status: "computed", ...account(legs.map((l) => ({ ...l, price: l.price.value })), release) };
}
