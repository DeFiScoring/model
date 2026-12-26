// Token amounts as integers. A change of decimals always names its direction,
// and a value that does not fit is refused instead of being cut silently.
import { FixedError, mulDiv, u256 } from "./fixed.mjs";

const places = (d) => { if (!Number.isInteger(d) || d < 0 || d > 77) throw new FixedError("bad_decimals"); return 10n ** BigInt(d); };

/** "1.5" with 6 decimals is 1500000n. More digits than the token has need a rounding mode. */
export function toUnits(text, decimals, mode) {
  const unit = places(decimals), m = /^(0|[1-9]\d*)(?:\.(\d+))?$/.exec(text);
  if (!m) throw new FixedError("bad_amount");
  const digits = m[2] ?? "", scale = 10n ** BigInt(digits.length), n = u256(BigInt(m[1] + digits));
  if ((n * unit) % scale !== 0n && !mode) throw new FixedError("inexact_amount");
  return mulDiv(n, unit, scale, mode ?? "floor");
}
export function fromUnits(units, decimals) {
  const unit = places(decimals); u256(units);
  const frac = decimals ? (units % unit).toString().padStart(decimals, "0").replace(/0+$/, "") : "";
  return `${units / unit}${frac ? `.${frac}` : ""}`;
}
/** Moves an amount from one number of decimals to another. Losing digits needs a rounding mode. */
export function rescale(units, from, to, mode) {
  const a = places(from), b = places(to);
  if ((units * b) % a !== 0n && !mode) throw new FixedError("inexact_amount");
  return mulDiv(units, b, a, mode ?? "floor");
}
