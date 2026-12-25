// uint256 fixed-point operations, defined by their mathematical meaning:
// round(a*b/c) with an explicit direction, refusing any intermediate that
// would not fit in 256 bits (where a contract would revert).

export const WAD = 10n ** 18n;
export const RAY = 10n ** 27n;
export const BPS = 10_000n;
export const U256_MAX = (1n << 256n) - 1n;
export const YEAR_SECONDS = 31_536_000n;

export class FixedError extends RangeError { constructor(code) { super(code); this.code = code; } }
export const u256 = (x) => {
  if (x < 0n) throw new FixedError("u256_underflow");
  if (x > U256_MAX) throw new FixedError("u256_overflow");
  return x;
};

/** round(a*b/c). half_up adds floor(c/2) before dividing, as integer half-up does. */
export function mulDiv(a, b, c, mode) {
  if (c === 0n) throw new FixedError("division_by_zero");
  const p = u256(u256(a) * u256(b));
  if (mode === "floor") return p / c;
  if (mode === "ceil") return p / c + (p % c === 0n ? 0n : 1n);
  if (mode === "half_up") return u256(p + c / 2n) / c;
  throw new TypeError("rounding_mode_required");
}

/** Interest factor (ray) for a constant annual rate (ray) over whole seconds. */
export function linearFactor(rate, seconds) { return u256(RAY + u256(rate * seconds) / YEAR_SECONDS); }

export function compoundFactor(rate, seconds, method) {
  if (seconds === 0n) return RAY;
  const rm = (a, b) => mulDiv(a, b, RAY, "half_up");
  if (method === "taylor3") { // 1 + x + x^2/2 + x^3/6, x = rate * t
    const x = u256(rate * seconds) / YEAR_SECONDS;
    return u256(RAY + x + rm(x, x / 2n + rm(x, x / 6n)));
  }
  if (method === "binomial3") { // first three terms of (1 + r)^n, r = per-second rate
    const p2 = rm(rate, rate) / (YEAR_SECONDS * YEAR_SECONDS);
    const p3 = rm(p2, rate) / YEAR_SECONDS;
    const n1 = seconds - 1n, n2 = seconds > 2n ? seconds - 2n : 0n;
    return u256(RAY + u256(rate * seconds) / YEAR_SECONDS + (seconds * n1 * p2) / 2n + (seconds * n1 * n2 * p3) / 6n);
  }
  throw new TypeError("unknown_interest_method");
}
