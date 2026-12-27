/**
 * The part of JSON Schema 2020-12 that the DSI schemas use, read at run time. There is no generated code, because a Worker
 * may not run any. A keyword that it does not know stops the program. The tests compare it with ajv.
 */
import { canonical, type Json, type JsonObject } from "./json.ts";

const KEYWORDS = new Set(
  "$schema $id $defs title description $ref additionalProperties anyOf const enum if items maxItems maxLength maximum minItems minLength minProperties minimum oneOf pattern properties required then type uniqueItems".split(
    " ",
  ),
);
const isObject = (v: Json | undefined): v is JsonObject => typeof v === "object" && v !== null && !Array.isArray(v);
const list = (v: Json | undefined): readonly Json[] => (Array.isArray(v) ? (v as readonly Json[]) : []);
const own = (o: JsonObject, key: string): Json | undefined => (Object.hasOwn(o, key) ? o[key] : undefined);

function hasType(value: Json, type: Json): boolean {
  switch (type) {
    case "null":
      return value === null;
    case "boolean":
    case "string":
    case "number":
      return typeof value === type;
    case "integer":
      return Number.isInteger(value);
    case "array":
      return Array.isArray(value);
    case "object":
      return isObject(value);
    default:
      throw new TypeError("unknown type in a schema");
  }
}

export class Schemas {
  readonly #byName = new Map<string, JsonObject>();
  readonly #patterns = new Map<string, RegExp>();

  add(name: string, schema: Json): this {
    if (!isObject(schema)) throw new TypeError("a schema is an object");
    this.#check(schema);
    this.#byName.set(name, schema);
    return this;
  }

  #check(node: Json | undefined): void {
    if (!isObject(node)) return;
    for (const key of Object.keys(node)) if (!KEYWORDS.has(key)) throw new TypeError(`schema keyword without support: ${key}`);
    for (const group of [node["properties"], node["$defs"]])
      if (isObject(group)) for (const child of Object.values(group)) this.#check(child);
    for (const child of [
      node["additionalProperties"],
      node["items"],
      node["if"],
      node["then"],
      ...list(node["anyOf"]),
      ...list(node["oneOf"]),
    ]) {
      this.#check(child);
    }
    const pattern = node["pattern"];
    if (typeof pattern === "string") this.#patterns.set(pattern, new RegExp(pattern, "u"));
  }

  /** Places and keywords of everything that is wrong, sorted. It never repeats a value. */
  problems(name: string, value: Json): string[] {
    const schema = this.#byName.get(name);
    if (!schema) throw new TypeError("unknown schema");
    const found = new Set<string>();
    for (const [at, keyword] of this.#walk(schema, value, "", name)) found.add(`schema:${at || "/"}:${keyword}`);
    return [...found].sort((a, b) => (a < b ? -1 : 1));
  }

  #resolve(ref: string, home: string): [Json, string] {
    const [file = "", pointer = ""] = ref.split("#");
    const name = file ? (file.split("/").at(-1) ?? "").replace(".v1.schema.json", "") : home;
    let node: Json | undefined = this.#byName.get(name);
    for (const part of pointer.split("/").filter(Boolean)) node = isObject(node) ? own(node, part) : undefined;
    if (node === undefined) throw new TypeError("a reference in a schema leads nowhere");
    return [node, name];
  }

  *#walk(node: Json, value: Json, at: string, home: string): Generator<[string, string]> {
    if (typeof node === "boolean") {
      if (!node) yield [at, "false schema"];
      return;
    }
    if (!isObject(node)) throw new TypeError("a schema is an object or a truth value");
    const type = node["type"];
    if (type !== undefined && !(Array.isArray(type) ? (type as readonly Json[]) : [type]).some((t) => hasType(value, t))) {
      yield [at, "type"];
      return;
    }
    const ref = node["$ref"];
    if (typeof ref === "string") {
      const [target, where] = this.#resolve(ref, home);
      yield* this.#walk(target, value, at, where);
    }
    if (node["const"] !== undefined && canonical(node["const"]) !== canonical(value)) yield [at, "const"];
    if (node["enum"] !== undefined && !list(node["enum"]).some((v) => canonical(v) === canonical(value))) yield [at, "enum"];
    yield* this.#combined(node, value, at, home);
    if (typeof value === "string") yield* this.#text(node, value, at);
    else if (typeof value === "number") {
      const { minimum, maximum } = node;
      if (typeof minimum === "number" && value < minimum) yield [at, "minimum"];
      if (typeof maximum === "number" && value > maximum) yield [at, "maximum"];
    } else if (Array.isArray(value)) yield* this.#list(node, value as readonly Json[], at, home);
    else if (isObject(value)) yield* this.#object(node, value, at, home);
  }

  *#combined(node: JsonObject, value: Json, at: string, home: string): Generator<[string, string]> {
    for (const keyword of ["anyOf", "oneOf"] as const) {
      if (node[keyword] === undefined) continue;
      const tries = list(node[keyword]).map((s) => [...this.#walk(s, value, at, home)]);
      const good = tries.filter((t) => t.length === 0).length;
      if (keyword === "anyOf" ? good > 0 : good === 1) continue;
      if (good === 0) yield* tries.flat();
      yield [at, keyword];
    }
    const condition = node["if"];
    if (condition !== undefined && [...this.#walk(condition, value, at, home)].length === 0) {
      const found = [...this.#walk(node["then"] ?? true, value, at, home)];
      if (found.length) yield* [...found, [at, "if"] as [string, string]];
    }
  }

  *#text(node: JsonObject, value: string, at: string): Generator<[string, string]> {
    const { minLength, maxLength, pattern } = node;
    const length = typeof minLength === "number" || typeof maxLength === "number" ? [...value].length : 0;
    if (typeof minLength === "number" && length < minLength) yield [at, "minLength"];
    if (typeof maxLength === "number" && length > maxLength) yield [at, "maxLength"];
    if (typeof pattern === "string" && !this.#patterns.get(pattern)?.test(value)) yield [at, "pattern"];
  }

  *#list(node: JsonObject, value: readonly Json[], at: string, home: string): Generator<[string, string]> {
    const { minItems, maxItems, uniqueItems, items } = node;
    if (typeof minItems === "number" && value.length < minItems) yield [at, "minItems"];
    if (typeof maxItems === "number" && value.length > maxItems) yield [at, "maxItems"];
    if (uniqueItems === true && new Set(value.map(canonical)).size !== value.length) yield [at, "uniqueItems"];
    if (items !== undefined) for (const [i, v] of value.entries()) yield* this.#walk(items, v, `${at}/${i}`, home);
  }

  *#object(node: JsonObject, value: JsonObject, at: string, home: string): Generator<[string, string]> {
    const { minProperties, required, additionalProperties } = node;
    if (typeof minProperties === "number" && Object.keys(value).length < minProperties) yield [at, "minProperties"];
    if (list(required).some((k) => typeof k === "string" && !Object.hasOwn(value, k))) yield [at, "required"];
    const known = isObject(node["properties"]) ? node["properties"] : {};
    for (const [key, item] of Object.entries(value)) {
      const child = own(known, key);
      const place = `${at}/${key.replaceAll("~", "~0").replaceAll("/", "~1")}`;
      if (child !== undefined) yield* this.#walk(child, item, place, home);
      else if (additionalProperties === false) yield [at, "additionalProperties"];
      else if (additionalProperties !== undefined && additionalProperties !== true)
        yield* this.#walk(additionalProperties, item, place, home);
    }
  }
}
