// Exact rational arithmetic over BigInt. Values are frozen {n, d} with d > 0
// and gcd(|n|, d) = 1, so equality is structural. No floating point enters or
// leaves this module except through toNumber(), which is for display only.

const gcd = (a, b) => { while (b) [a, b] = [b, a % b]; return a; };
const abs = (x) => (x < 0n ? -x : x);

export function rat(n, d = 1n) {
  n = BigInt(n); d = BigInt(d);
  if (d === 0n) throw new RangeError("rational_zero_denominator");
  if (d < 0n) { n = -n; d = -d; }
  const g = gcd(abs(n), d) || 1n;
  return Object.freeze({ n: n / g, d: d / g });
}
export const ZERO = rat(0n);
export const ONE = rat(1n);

/** Parse "a", "a/b" or a plain decimal such as "-1.25". Exponents are refused. */
export function parse(s) {
  if (typeof s === "bigint") return rat(s);
  if (typeof s !== "string") throw new TypeError("rational_parse_needs_string");
  let m;
  if ((m = /^(-?\d+)\/(\d+)$/.exec(s))) return rat(BigInt(m[1]), BigInt(m[2]));
  if ((m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(s))) {
    const f = m[3] ?? "";
    return rat(BigInt(m[1] + m[2] + f), 10n ** BigInt(f.length));
  }
  throw new TypeError("rational_parse_invalid");
}

export const add = (a, b) => rat(a.n * b.d + b.n * a.d, a.d * b.d);
export const sub = (a, b) => rat(a.n * b.d - b.n * a.d, a.d * b.d);
export const mul = (a, b) => rat(a.n * b.n, a.d * b.d);
export const div = (a, b) => rat(a.n * b.d, a.d * b.n);
export const neg = (a) => rat(-a.n, a.d);
export const cmp = (a, b) => { const x = a.n * b.d - b.n * a.d; return x < 0n ? -1 : x > 0n ? 1 : 0; };
export const eq = (a, b) => a.n === b.n && a.d === b.d;
export const lt = (a, b) => cmp(a, b) < 0;
export const min = (a, b) => (cmp(a, b) <= 0 ? a : b);
export const max = (a, b) => (cmp(a, b) >= 0 ? a : b);
export const sum = (xs) => xs.reduce(add, ZERO);
export const absr = (a) => (a.n < 0n ? neg(a) : a);

/** Integer rounding toward -inf, +inf, or nearest with ties away from zero. */
export function floor(a) { const q = a.n / a.d; return a.n < 0n && a.n % a.d !== 0n ? q - 1n : q; }
export const ceil = (a) => -floor(neg(a));
export function halfUp(a) { const r = floor(rat(2n * abs(a.n) + a.d, 2n * a.d)); return a.n < 0n ? -r : r; }

export const toString = (a) => (a.d === 1n ? a.n.toString() : `${a.n}/${a.d}`);
/** Fixed-scale decimal text. The rounding mode is mandatory: there is no default. */
export function toFixed(a, digits, mode) {
  const f = { floor, ceil, halfUp }[mode];
  if (!f) throw new TypeError("rounding_mode_required");
  const v = f(mul(a, rat(10n ** BigInt(digits))));
  const s = abs(v).toString().padStart(digits + 1, "0");
  const body = digits ? `${s.slice(0, -digits)}.${s.slice(-digits)}` : s;
  return (v < 0n ? "-" : "") + body;
}
/** Display only. Never feed the result back into a deterministic calculation. */
export function toNumber(a) {
  const neg_ = a.n < 0n, n = abs(a.n);
  if (n === 0n) return 0;
  const shift = BigInt(n.toString(2).length - a.d.toString(2).length);
  const k = 60n - shift; // keep about 60 significant bits
  const q = k >= 0n ? (n << k) / a.d : n / (a.d << -k);
  const v = Number(q) * 2 ** Number(-k);
  return neg_ ? -v : v;
}
