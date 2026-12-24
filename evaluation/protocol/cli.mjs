#!/usr/bin/env node
// build   write the generated suite files
// answers write the expected answers to a directory outside this checkout
// verify  fail when the files on disk differ from a fresh build, a schema or a
//         manifest rule is broken, or a repair oracle does not hold
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, relative, resolve, sep } from "node:path";
import Ajv2020 from "ajv/dist/2020.js";
import { fileURLToPath } from "node:url";
import { suite, ARTIFACTS, render, manifestProblems } from "./suite.mjs";
import { runTrustedRepair } from "./exec.mjs";
import { sha256Hex } from "../../src/validation/kernel/canonical.mjs";

const at = (p) => fileURLToPath(new URL(p, import.meta.url));
const json = (p) => JSON.parse(readFileSync(at(p), "utf8"));

const ajv = new Ajv2020({ strict: true, strictRequired: false, allErrors: true, allowUnionTypes: true });
const compiled = new Map();
/** Schema problems of a generated document: "manifest", "tasks" or "answers". */
export function schemaProblems(kind, doc) {
  if (!compiled.has(kind)) compiled.set(kind, ajv.compile(json(`schemas/${kind}.v1.schema.json`)));
  const check = compiled.get(kind);
  return check(doc) ? [] : check.errors.map((e) => `${kind} ${e.instancePath || "/"}: ${e.keyword}`);
}

/** Broken code must fail every f2p test and pass every p2p test; the reference must pass all. */
export async function repairOracleProblems(answers, tasks) {
  const p = [];
  for (const a of answers.answers.filter((x) => x.type === "repair")) {
    const files = tasks.tasks.find((t) => t.id === a.id).input.files, spec = { files, ...a };
    const before = await runTrustedRepair(spec, {}), after = await runTrustedRepair(spec, a.reference);
    for (const [n, ok] of Object.entries(before.f2p)) if (ok) p.push(`${a.id}: f2p test ${n} already passes`);
    if (before.regressed) p.push(`${a.id}: p2p fails before the change: ${before.failures.filter((f) => f.startsWith("p2p")).join("; ")}`);
    if (!after.resolved) p.push(`${a.id}: reference fails: ${after.failures.join("; ")}`);
  }
  return p;
}

export async function verify() {
  const s = suite(), p = [];
  for (const [k, file] of Object.entries(ARTIFACTS)) {
    let disk = null; try { disk = readFileSync(at(file), "utf8"); } catch { /* reported below */ }
    if (disk !== render(s[k])) p.push(`${file}: differs from a fresh build`);
  }
  for (const k of ["manifest", "tasks", "answers"]) p.push(...schemaProblems(k, s[k]));
  p.push(...manifestProblems(s.manifest), ...(await repairOracleProblems(s.answers, s.tasks)));
  return p;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const cmd = process.argv[2];
  if (cmd === "build") {
    for (const [k, file] of Object.entries(ARTIFACTS)) { mkdirSync(dirname(at(file)), { recursive: true }); const text = render(suite()[k]); writeFileSync(at(file), text); console.log(`${sha256Hex(text)}  ${file}`); }
  } else if (cmd === "answers") {
    const dir = resolve(process.argv[3] ?? "."), inside = relative(at("../.."), dir);
    if (!process.argv[3] || inside === "" || !(inside === ".." || inside.startsWith(`..${sep}`))) { console.error("answers: give a directory outside this checkout"); process.exitCode = 2; }
    else { mkdirSync(dir, { recursive: true, mode: 0o700 }); writeFileSync(resolve(dir, "answers.v1.json"), render(suite().answers), { mode: 0o600 }); console.log("answers.v1.json written; keep it out of every index, corpus and training set"); }
  } else if (cmd === "verify") {
    const p = await verify();
    p.forEach((x) => console.error(x));
    console.log(p.length ? `FAILED: ${p.length} problem(s)` : `OK: ${suite().manifest.slots.length} cases reproduced, oracles hold`);
    process.exitCode = p.length ? 1 : 0;
  } else { console.error("usage: cli.mjs build | answers DIR | verify"); process.exitCode = 2; }
}
