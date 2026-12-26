/* Validates structured model output against a small JSON Schema subset (#10).
 * A schema that uses any other keyword is rejected, so nothing is silently
 * left unchecked. */
const KEYWORDS = new Set(["type", "properties", "required", "additionalProperties", "items", "enum", "const", "minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum", "description", "title", "$schema", "$id"]);
const TYPES = ["object", "array", "string", "number", "integer", "boolean", "null"];
const plain = (o) => o !== null && typeof o === "object" && !Array.isArray(o);
const typeOf = (v) => (v === null ? "null" : Array.isArray(v) ? "array" : typeof v);
const isType = (v, t) => (t === "integer" ? Number.isSafeInteger(v) : t === "number" ? typeof v === "number" && Number.isFinite(v) : typeOf(v) === t);

export function schemaProblems(s, at = "$", depth = 0) {
  if (depth > 16) return [`${at}: too deep`];
  if (!plain(s)) return [`${at}: schema must be an object`];
  const out = Object.keys(s).filter((k) => !KEYWORDS.has(k)).map((k) => `${at}: unsupported keyword ${k}`);
  const types = s.type === undefined ? [] : [].concat(s.type);
  if (types.some((t) => !TYPES.includes(t))) out.push(`${at}: unknown type`);
  if (s.properties !== undefined && !plain(s.properties)) out.push(`${at}: properties must be an object`);
  else for (const [k, v] of Object.entries(s.properties ?? {})) out.push(...schemaProblems(v, `${at}.${k}`, depth + 1));
  if (s.additionalProperties !== undefined && typeof s.additionalProperties !== "boolean") out.push(`${at}: additionalProperties must be boolean`);
  const wants = (ok, keys, what) => { for (const k of keys) if (s[k] !== undefined && !ok(s[k])) out.push(`${at}: ${k} must be ${what}`); };
  wants((v) => Array.isArray(v) && v.every((x) => typeof x === "string"), ["required"], "a list of names");
  wants((v) => Array.isArray(v) && v.length > 0, ["enum"], "a non-empty list");
  wants((v) => Number.isSafeInteger(v) && v >= 0, ["minLength", "maxLength", "minItems", "maxItems"], "a count");
  wants(Number.isFinite, ["minimum", "maximum"], "a number");
  if (s.items !== undefined) out.push(...schemaProblems(s.items, `${at}[]`, depth + 1));
  return out;
}
export function validateAgainst(v, s, at = "$", out = []) {
  if (out.length >= 20) return out;
  if (s.type !== undefined && ![].concat(s.type).some((t) => isType(v, t))) { out.push(`${at}: expected ${[].concat(s.type).join("|")}`); return out; }
  if (s.const !== undefined && JSON.stringify(v) !== JSON.stringify(s.const)) out.push(`${at}: const`);
  if (s.enum !== undefined && !s.enum.some((e) => JSON.stringify(e) === JSON.stringify(v))) out.push(`${at}: enum`);
  if (typeof v === "string") {
    // JSON Schema counts characters. `length` counts UTF-16 units and gives 2 for an emoji.
    const n = [...v].length;
    if (s.minLength !== undefined && n < s.minLength) out.push(`${at}: minLength`);
    if (s.maxLength !== undefined && n > s.maxLength) out.push(`${at}: maxLength`);
  }
  if (typeof v === "number") {
    if (s.minimum !== undefined && v < s.minimum) out.push(`${at}: minimum`);
    if (s.maximum !== undefined && v > s.maximum) out.push(`${at}: maximum`);
  }
  if (Array.isArray(v)) {
    if (s.minItems !== undefined && v.length < s.minItems) out.push(`${at}: minItems`);
    if (s.maxItems !== undefined && v.length > s.maxItems) out.push(`${at}: maxItems`);
    if (s.items) v.forEach((x, i) => validateAgainst(x, s.items, `${at}[${i}]`, out));
  } else if (plain(v)) {
    for (const k of s.required ?? []) if (!Object.hasOwn(v, k)) out.push(`${at}.${k}: required`);
    for (const [k, x] of Object.entries(v)) {
      if (s.properties && Object.hasOwn(s.properties, k)) validateAgainst(x, s.properties[k], `${at}.${k}`, out);
      else if (s.additionalProperties === false) out.push(`${at}: unexpected property`);
    }
  }
  return out;
}
