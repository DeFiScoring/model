import assert from "node:assert/strict";
import { test } from "node:test";
import { Ajv2020 } from "ajv/dist/2020.js";
import {
  type Actor,
  assertWellFormed,
  type Budget,
  type Check,
  CONTRACTS,
  type ContractName,
  type Decision,
  type Evidence,
  formProblems,
  type GitCitation,
  isWellFormed,
  type Json,
  type JsonObject,
  KINDS,
  type Permission,
  type Receipt,
  type Task,
} from "../src/index.ts";
import { Schemas } from "../src/schema.ts";
import { read, refused } from "./support.ts";

const samples = (read("migration/contracts/vectors/contracts.v1.json") as JsonObject)["samples"] as JsonObject;
const schema = (name: string) => read(`contracts/schemas/${name}.v1.schema.json`) as JsonObject;
const sample = (name: string): JsonObject => samples[name] as JsonObject;

test("the samples are well formed, and a change is seen", async () => {
  for (const name of CONTRACTS) {
    assert.deepEqual(formProblems(name, sample(name)), [], name);
    assert.ok(formProblems(name, { ...sample(name), surprise: 1 }).includes("schema:/:additionalProperties"));
    assert.ok(formProblems(name, { ...sample(name), schema: "dsi.other.v9" }).includes("schema:/schema:const"));
    for (const wrong of [null, [], "x", 1, true]) assert.equal(isWellFormed(name, wrong), false);
  }
  await refused("invalid_task", () => assertWellFormed("task", { ...sample("task"), goal: "SECRET".repeat(1000) }));
});

test("the shared changes give the same problems of form", () => {
  const cases = (read("migration/contracts/vectors/contracts.v1.json") as JsonObject)["cases"] as readonly JsonObject[];
  assert.ok(cases.length > 80);
  for (const { contract, name, changes, problems } of cases) {
    let value = structuredClone(sample(contract as string)) as Json;
    for (const [pointer, change] of Object.entries(changes as JsonObject)) {
      const path = pointer.split("/").slice(1);
      const last = path.pop();
      if (last === undefined) {
        value = change;
        continue;
      }
      const parent = path.reduce((v, k) => v[k] as Record<string, Json>, value as Record<string, Json>);
      if (typeof change === "object" && change !== null && "$delete" in change) delete parent[last];
      else if (Array.isArray(parent)) parent.splice(Number(last), Number.POSITIVE_INFINITY, change);
      else parent[last] = change;
    }
    // The rules between fields belong to the native side.
    const form = (problems as readonly string[]).filter((p) => p.startsWith("schema:"));
    assert.deepEqual(formProblems(contract as ContractName, value), form, `${contract} ${name}`);
  }
});

test("the types name exactly the fields of the schemas", () => {
  // Each table must list every field of its type, or this file does not compile.
  const all = <T>(fields: Record<keyof T, true>) => Object.keys(fields).sort();
  const fields = (o: Json | undefined) => Object.keys((o as JsonObject)["properties"] as JsonObject).sort();
  const t = true as const;
  const at = (o: JsonObject, ...path: string[]) => path.reduce<Json | undefined>((v, k) => (v as JsonObject)[k], o);
  const id = { schema: t, id: t };
  const common = schema("common");
  assert.deepEqual(all<Actor>({ id: t, role: t, kind: t }), fields(at(common, "$defs", "actor")));
  assert.deepEqual(
    all<Budget>({ max_steps: t, max_wall_ms: t, max_tokens: t, max_files: t, max_changed_lines: t }),
    fields(at(common, "$defs", "budget")),
  );
  assert.deepEqual(
    all<Evidence>({
      ...id,
      kind: t,
      trust: t,
      admission: t,
      classification: t,
      summary: t,
      content_digest: t,
      citations: t,
      produced_by: t,
      produced_at: t,
      parents: t,
    }),
    fields(schema("evidence")),
  );
  assert.deepEqual(
    all<Task>({
      ...id,
      parent: t,
      title: t,
      goal: t,
      profile: t,
      mode: t,
      state: t,
      target: t,
      scope: t,
      depends_on: t,
      evidence_ids: t,
      missing_evidence: t,
      budget: t,
      lease: t,
      checkpoint: t,
      terminal_reason: t,
      created_at: t,
      updated_at: t,
    }),
    fields(schema("task")),
  );
  assert.deepEqual(
    all<Permission>({
      ...id,
      actor: t,
      task_id: t,
      purpose: t,
      operation: t,
      tool: t,
      inputs: t,
      paths: t,
      host: t,
      max_bytes: t,
      budget: t,
      approval_digest: t,
      requested_at: t,
      expires_at: t,
    }),
    fields(schema("permission")),
  );
  assert.deepEqual(
    all<Decision>({
      ...id,
      kind: t,
      subject: t,
      outcome: t,
      reason: t,
      decided_by: t,
      policy_digest: t,
      evidence_ids: t,
      decided_at: t,
      expires_at: t,
    }),
    fields(schema("decision")),
  );
  assert.deepEqual(
    all<Receipt>({
      ...id,
      task_id: t,
      subject: t,
      repo: t,
      base_sha: t,
      author: t,
      verifier: t,
      independent: t,
      checks: t,
      counts: t,
      result: t,
      input_digests: t,
      output_digests: t,
      environment: t,
      limitations: t,
      started_at: t,
      finished_at: t,
    }),
    fields(schema("receipt")),
  );
  assert.deepEqual(
    all<Check>({ id: t, argv: t, required: t, outcome: t, exit_code: t, output_digest: t }),
    fields(at(schema("receipt"), "properties", "checks", "items")),
  );
  assert.deepEqual(
    all<GitCitation>({
      schema: t,
      kind: t,
      repo: t,
      commit: t,
      path: t,
      blob: t,
      start_line: t,
      end_line: t,
      start_byte: t,
      end_byte: t,
      span_sha256: t,
    }),
    fields((schema("citation")["oneOf"] as readonly Json[])[0]),
  );
});

test("the error kinds are those of the shared exit codes", () => {
  const codes = Object.keys((read("contracts/exit-codes.v1.json") as JsonObject)["codes"] as JsonObject);
  assert.deepEqual([...KINDS, "ok"].sort(), codes.sort());
});

test("random changes give the same problems as ajv", () => {
  const ajv = new Ajv2020({ strict: true, strictRequired: false, allErrors: true, allowUnionTypes: true });
  ajv.addSchema(schema("common"));
  let seed = 11;
  const next = (n: number) => {
    seed = (Math.imul(seed, 1103515245) + 12345) >>> 0;
    return Math.floor((seed / 2 ** 32) * n);
  };
  const values: Json[] = [
    null,
    true,
    0,
    -1,
    1.5,
    1.0,
    "",
    "a\n",
    "2026-02-30T00:00:00Z",
    [],
    {},
    "model",
    "human",
    "x".repeat(600),
    "a/../b",
    "😀".repeat(70),
    "src/",
  ];
  const change = (value: Json): Json => {
    const out = structuredClone(value) as Record<string, Json>;
    let parent: Record<string, Json> = out;
    for (;;) {
      const keys = Object.keys(parent);
      const key = keys[next(keys.length)];
      if (key === undefined) return out;
      const child = parent[key];
      if (typeof child === "object" && child !== null && next(3) > 0) {
        parent = child as Record<string, Json>;
        continue;
      }
      const what = next(6);
      if (what === 0 && !Array.isArray(parent)) delete parent[key];
      else if (what === 1 && !Array.isArray(parent)) parent["ex~tra/"] = 1;
      else parent[key] = what === 2 && child !== undefined ? [child, child] : (values[next(values.length)] ?? null);
      return out;
    }
  };
  let broken = 0;
  for (const name of ["citation", ...CONTRACTS.filter((c) => c !== "citation")] as const) {
    const validate = ajv.compile(schema(name));
    for (let i = 0; i < 1500; i++) {
      let value = change(sample(name));
      if (next(3) === 0) value = change(value);
      const theirs = validate(value)
        ? []
        : [...new Set((validate.errors ?? []).map((e) => `schema:${e.instancePath || "/"}:${e.keyword}`))].sort();
      assert.deepEqual(formProblems(name, value), theirs, `${name}: ${JSON.stringify(value).slice(0, 1200)}`);
      broken += theirs.length > 0 ? 1 : 0;
    }
  }
  assert.ok(broken > 5000);
});

test("an unknown schema keyword stops", () => {
  assert.throws(() => new Schemas().add("x", { properties: { a: { format: "email" } } }), /without support: format/);
  assert.throws(() => new Schemas().add("x", { items: { minContains: 1 } }), /without support/);
});
