// Exact rational arithmetic on BigInt. Every reference value in this package is
// computed here, so no result depends on binary floating point.

const gcd = (a, b) => { a = a < 0n ? -a : a; b = b < 0n ? -b : b; while (b) [a, b] = [b, a % b]; return a; };

export class Q {
  constructor(n, d = 1n) {
    if (typeof n !== "bigint" || typeof d !== "bigint") throw new TypeError("Q needs BigInt");
    if (d === 0n) throw new RangeError("division_by_zero");
    if (d < 0n) { n = -n; d = -d; }
    const g = gcd(n, d) || 1n;
    this.n = n / g; this.d = d / g;
    Object.freeze(this);
  }
  add(o) { o = q(o); return new Q(this.n * o.d + o.n * this.d, this.d * o.d); }
  sub(o) { o = q(o); return new Q(this.n * o.d - o.n * this.d, this.d * o.d); }
  mul(o) { o = q(o); return new Q(this.n * o.n, this.d * o.d); }
  div(o) { o = q(o); return new Q(this.n * o.d, this.d * o.n); }
  neg() { return new Q(-this.n, this.d); }
  abs() { return this.n < 0n ? this.neg() : this; }
  cmp(o) { o = q(o); const x = this.n * o.d - o.n * this.d; return x < 0n ? -1 : x > 0n ? 1 : 0; }
  eq(o) { return this.cmp(o) === 0; }
  lt(o) { return this.cmp(o) < 0; }
  lte(o) { return this.cmp(o) <= 0; }
  gt(o) { return this.cmp(o) > 0; }
  gte(o) { return this.cmp(o) >= 0; }
  floor() { const t = this.n / this.d; return this.n < 0n && this.n % this.d !== 0n ? t - 1n : t; }
  ceil() { return -this.neg().floor(); }
  /** Nearest integer. half_up: ties towards +infinity (as Math.round); half_away: ties away from zero. */
  round(mode = "half_up") {
    if (mode === "half_up") return this.add(new Q(1n, 2n)).floor();
    if (mode === "half_away") return this.n < 0n ? -this.neg().round() : this.round();
    if (mode === "down") return this.floor();
    if (mode === "up") return this.ceil();
    throw new TypeError(`rounding mode ${mode}`);
  }
  /** Fixed decimal string with `places` digits. */
  toFixed(places, mode = "half_up") {
    const scale = 10n ** BigInt(places);
    const i = this.mul(new Q(scale)).round(mode);
    const neg = i < 0n, a = (neg ? -i : i).toString().padStart(places + 1, "0");
    const body = places ? `${a.slice(0, -places)}.${a.slice(-places)}` : a;
    return neg ? `-${body}` : body;
  }
  /** Nearest double or very close to it. Large terms are scaled first, because Number() of a big BigInt is Infinity. */
  toNumber() {
    const a = this.n < 0n ? -this.n : this.n, bits = (x) => x.toString(2).length;
    if (bits(a) < 1000 && bits(this.d) < 1000) return Number(this.n) / Number(this.d);
    const shift = bits(this.d) - bits(a) + 64; // keep 64 significant bits of the quotient
    const v = shift >= 0 ? (a << BigInt(shift)) / this.d : a / (this.d << BigInt(-shift));
    let x = Number(v); for (let k = shift; k !== 0;) { const s = Math.max(-1000, Math.min(1000, k)); x *= 2 ** -s; k -= s; }
    return this.n < 0n ? -x : x;
  }
  toString() { return this.d === 1n ? `${this.n}` : `${this.n}/${this.d}`; }
  toJSON() { return this.toString(); }
}

const DEC = /^([+-]?)(\d+)(?:\.(\d+))?$/, FRAC = /^([+-]?\d+)\/(\d+)$/;
/** Exact value of a BigInt, a safe integer, a decimal string or "n/d". Non-integer Numbers are refused. */
export function q(v) {
  if (v instanceof Q) return v;
  if (typeof v === "bigint") return new Q(v);
  if (typeof v === "number") {
    if (!Number.isSafeInteger(v)) throw new TypeError("a non-integer Number is not exact; pass a decimal string or fromDouble()");
    return new Q(BigInt(v));
  }
  if (typeof v === "string") {
    let m = DEC.exec(v);
    if (m) { const f = m[3] ?? ""; const n = BigInt(m[2] + f); return new Q(m[1] === "-" ? -n : n, 10n ** BigInt(f.length)); }
    m = FRAC.exec(v);
    if (m) return new Q(BigInt(m[1]), BigInt(m[2]));
  }
  throw new TypeError(`not an exact number: ${typeof v === "string" ? JSON.stringify(v) : typeof v}`);
}
/** The exact rational value of an IEEE-754 double. */
export function fromDouble(x) {
  if (!Number.isFinite(x)) throw new TypeError("non_finite_number");
  let d = 1n;
  while (!Number.isInteger(x)) { x *= 2; d *= 2n; }
  return new Q(BigInt(x), d);
}
export const isExact = (v) => { try { q(v); return true; } catch { return false; } };
export const sum = (xs) => xs.reduce((a, b) => a.add(b), new Q(0n));
export const minQ = (xs) => xs.reduce((a, b) => (q(b).lt(a) ? q(b) : a), q(xs[0]));
export const maxQ = (xs) => xs.reduce((a, b) => (q(b).gt(a) ? q(b) : a), q(xs[0]));

export function isqrt(n) {
  if (n < 0n) throw new RangeError("isqrt of a negative");
  if (n < 2n) return n;
  let x = 1n << BigInt((n.toString(2).length + 1) >> 1);
  for (;;) { const y = (x + n / x) >> 1n; if (y >= x) return x; x = y; }
}
/** sqrt(v) as a decimal string, rounded half-up at `places`, decided exactly. */
export function sqrtFixed(v, places) {
  v = q(v);
  if (v.lt(0)) throw new RangeError("sqrt of a negative");
  const s = 10n ** BigInt(places);
  // r = floor(sqrt(v)*s); round up when v*s^2 >= (r + 1/2)^2
  const scaled = v.mul(new Q(s * s));
  let r = isqrt(scaled.floor());
  if (scaled.mul(4).gte(new Q((2n * r + 1n) ** 2n))) r += 1n;
  return new Q(r, s).toFixed(places);
}
