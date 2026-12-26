// Finds where a file states a value for a name (#13): `ttl_s = 300`, "ttl_s": 300, `ttl_s` is 300.
const literal = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const NUMBER = "-?(?:0x[\\da-f]+|\\d[\\d_,]*(?:\\.\\d+)?(?:e[+-]?\\d+)?)n?";
const PRODUCT = `${NUMBER}(?:\\s*\\*\\s*${NUMBER})*`;

/** One spelling for one value: 86_400, 24 * 60 * 60 and 86400 are the same number. Returns null when it is not a plain value. */
export function normalValue(raw) {
  const s = raw.trim();
  if (new RegExp(`^${PRODUCT}$`, "i").test(s)) {
    const parts = s.split("*").map((p) => p.trim().replace(/n$/, "").replace(/[_,]/g, ""));
    // Whole numbers stay exact, because amounts in the smallest unit are larger than a double can hold.
    if (parts.every((p) => /^-?(?:0x[\da-f]+|\d+)$/i.test(p))) return String(parts.reduce((n, p) => n * (p.startsWith("-") ? -BigInt(p.slice(1)) : BigInt(p)), 1n));
    const n = parts.reduce((x, p) => x * Number(p), 1);
    return Number.isFinite(n) ? String(n) : null;
  }
  if (/^(?:true|false|null)$/.test(s)) return s;
  const q = /^(["'`])([^"'`\\\n]{0,120})\1$/.exec(s);
  return q ? JSON.stringify(q[2]) : null;
}

/** Every line that gives the name a plain value. A comparison, a type or a computed value is not one. */
export function statedValues(bytes, name) {
  if (bytes.indexOf(name) < 0) return [];
  const text = bytes.toString("utf8"), out = [];
  const value = `(${PRODUCT}|true|false|null|"[^"\\\\\\n]{0,120}"|'[^'\\\\\\n]{0,120}'|\`[^\`\\\\\\n]{0,120}\`)`;
  const re = new RegExp(`(?<![\\w$.-])["'\`]?${literal(name)}["'\`]?(?:\\s*(?::(?!:)|=(?![=>]))|\\s+(?:is|equals)(?!\\s+not)|\\s+of)\\s*${value}(?![\\w$.(]|\\s*[-+/*%?&|<>=])`, "gi");
  for (const m of text.matchAll(re)) {
    if (!m[0].includes(name)) continue;
    const v = normalValue(m[1]);
    if (v !== null) out.push({ value: v, line: text.slice(0, m.index).split("\n").length });
  }
  return out;
}
