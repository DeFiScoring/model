// Static checks on the combined tree for faults that no single branch can show. Files are read as text and never run.
import { existsSync, globSync, readFileSync } from "node:fs";
import path from "node:path";
import { extractFacts } from "../../../src/index/facts.mjs";
import { compare, sha256 } from "../../../src/lib/canonical.mjs";
import { floorOf, satisfies } from "./rehearse.mjs";

const ROOTS = "{src,policy,evaluation,intake,benchmarks,ops}/**/*.mjs";
const posix = (p) => p.split(path.sep).join("/");
/** Imports that the syntax tree shows. A file that is written down as text inside a template imports nothing. */
const importsOf = (file, text) => (extractFacts(file, "javascript", Buffer.from(text)).imports ?? []).filter((i) => i.specifier !== null && ["static", "reexport", "dynamic"].includes(i.kind)).map((i) => [i.specifier, i.kind === "dynamic"]);

/** The strongly connected groups of a graph { node: [node] } with more than one member, or a member that needs itself. */
export function cycles(graph) {
  const index = new Map();
  const low = new Map();
  const stack = [];
  const on = new Set();
  const out = [];
  const visit = (v) => {
    index.set(v, index.size); low.set(v, index.get(v)); stack.push(v); on.add(v);
    for (const w of graph[v] ?? []) {
      if (!index.has(w)) { visit(w); low.set(v, Math.min(low.get(v), low.get(w))); } else if (on.has(w)) low.set(v, Math.min(low.get(v), index.get(w)));
    }
    if (low.get(v) !== index.get(v)) return;
    const group = [];
    let w;
    do { w = stack.pop(); on.delete(w); group.push(w); } while (w !== v);
    if (group.length > 1 || (graph[v] ?? []).includes(v)) out.push(group.sort(compare));
  };
  for (const v of Object.keys(graph).sort(compare)) if (!index.has(v)) visit(v);
  return out.sort((a, b) => compare(a[0], b[0]));
}

/** The area of a file is what one issue owns. Falls back to the directory. */
function areaOf(ownership, file) {
  let best = null;
  for (const p of ownership.paths) if ((p.prefix.endsWith("/") ? file.startsWith(p.prefix) : file === p.prefix) && (!best || p.prefix.length > best.prefix.length)) best = p;
  return best;
}

export function audit(dir) {
  const read = (p) => readFileSync(path.join(dir, p), "utf8");
  const json = (p) => JSON.parse(read(p));
  const problems = [];
  const add = (code, detail) => problems.push({ code, detail });
  const files = globSync(ROOTS, { cwd: dir }).map(posix).filter((f) => !f.includes("/fixtures/")).sort(compare);
  const ownership = json("contracts/ownership.v1.json");
  const pkg = json("package.json");
  const declared = new Set([...Object.keys(pkg.dependencies ?? {}), ...Object.keys(pkg.devDependencies ?? {})]);
  const runtime = new Set(Object.keys(pkg.dependencies ?? {}));

  // Imports: every target exists, every package is a declared runtime dependency, and no cycle at load time.
  const graph = {};
  const areas = {};
  for (const f of files) {
    const text = read(f);
    graph[f] = [];
    for (const [spec, lazy] of importsOf(f, text)) {
      if (spec.startsWith(".")) {
        const to = posix(path.normalize(path.join(path.dirname(f), spec)));
        if (!existsSync(path.join(dir, to))) { add("missing_module", `${f} -> ${to}`); continue; }
        if (!lazy) graph[f].push(to);
        const a = areaOf(ownership, f)?.issue;
        const b = areaOf(ownership, to)?.issue;
        if (a && b && a !== b && b !== ownership.shared_owner) (areas[a] ??= new Set()).add(b);
      } else if (!spec.startsWith("node:")) {
        const name = spec.split("/").slice(0, spec.startsWith("@") ? 2 : 1).join("/");
        if (!declared.has(name)) add("undeclared_dependency", `${f} -> ${name}`);
        else if (!runtime.has(name) && f.startsWith("src/")) add("development_dependency_at_run_time", `${f} -> ${name}`);
      }
    }
  }
  const loops = cycles(graph);
  for (const c of loops) add("import_cycle", c.join(" "));

  // Roles: every role that code names must exist, and a service role that nothing uses is a missing integration.
  const defs = json("contracts/schemas/common.v1.schema.json").$defs;
  const roles = new Set(defs.role.enum);
  const services = defs.service_role?.enum ?? [];
  const used = new Set();
  for (const f of files) for (const m of read(f).matchAll(/\bkind:\s*["'](?:human|model|tool)["'][^{}]*?\brole:\s*["']([a-z][a-z-]+)["']|\brole:\s*["']([a-z][a-z-]+)["'][^{}]*?\bkind:\s*["'](?:human|model|tool)["']/g)) {
    const r = m[1] ?? m[2];
    used.add(r);
    if (!roles.has(r)) add("unknown_role", `${f}: ${r}`);
  }
  const profiles = existsSync(path.join(dir, "src/orchestration/profiles.v1.json")) ? Object.keys(json("src/orchestration/profiles.v1.json").profiles) : [];
  for (const p of profiles) if (!roles.has(p)) add("unknown_role", `profiles.v1.json: ${p}`);
  const policy = existsSync(path.join(dir, "policy/capabilities/policy.v1.json")) ? Object.keys(json("policy/capabilities/policy.v1.json").roles) : [];
  for (const p of policy) if (!roles.has(p)) add("unknown_role", `policy.v1.json: ${p}`);
  const specialists = [...roles].filter((r) => r !== "human-owner" && !services.includes(r));

  // Commands: discovery stops at a duplicate name, so report it with both files.
  const commands = {};
  for (const f of files.filter((x) => x.startsWith("src/") && x.endsWith("/command.mjs"))) {
    const name = /export const name = ["']([\w-]+)["']/.exec(read(f))?.[1];
    if (!name) add("command_without_name", f);
    else if (commands[name]) add("duplicate_command", `${commands[name]} ${f}`);
    else commands[name] = f;
  }

  // Schemas: one identifier, one definition.
  const ids = {};
  for (const f of globSync("**/*.schema.json", { cwd: dir, exclude: (p) => posix(String(p)).startsWith("node_modules") }).map(posix).sort(compare)) {
    const id = json(f).$id;
    if (id && ids[id]) add("duplicate_schema_id", `${ids[id]} ${f}`); else if (id) ids[id] = f;
  }

  // The same exported helper in several areas. Not a fault, but each copy can drift on its own.
  const helpers = {};
  for (const f of files) for (const m of read(f).matchAll(/^export (?:async )?(?:function|const) (\w+)/gm)) if (/^(?:canonical|digest|sha256|sha256Hex|compare|utcMs|instant|parseUtc|rational|deepFreeze|prng|redact|secretKind|withLock)$/i.test(m[1])) (helpers[m[1]] ??= []).push(f);
  const repeated = Object.entries(helpers).filter(([, v]) => v.length > 1).map(([name, v]) => ({ name, files: v.sort(compare) })).sort((a, b) => compare(a.name, b.name));

  // Who checks which shared contract, and which private formats cross from one area to another.
  const contracts = {};
  const formats = {};
  for (const f of files) {
    const issue = areaOf(ownership, f)?.issue ?? 0;
    const text = read(f);
    for (const m of text.matchAll(/\b(?:assertContract|problems)\(\s*["'](task|evidence|citation|permission|decision|receipt)["']/g)) (contracts[m[1]] ??= new Set()).add(issue);
    for (const m of text.matchAll(/["'](dsi[.-][a-z][a-z0-9.-]*(?:\.v|\/)\d+)["']/g)) (formats[m[1]] ??= new Set()).add(issue);
  }
  const lists = (o, min) => Object.fromEntries(Object.entries(o).filter(([, v]) => v.size >= min).sort((a, b) => compare(a[0], b[0])).map(([k, v]) => [k, [...v].sort((a, b) => a - b)]));

  const lock = json("package-lock.json");
  if (lock.packages?.[""]?.engines?.node !== pkg.engines?.node) add("lock_engines_differ", "package-lock.json");
  // A clean install fails at the declared minimum when a locked package needs a newer Node. The newest Node hides that.
  const { floor } = floorOf([pkg.engines?.node ?? ""]);
  if (floor) for (const [k, p] of Object.entries(lock.packages ?? {})) if (k && p.engines?.node && !satisfies(floor, p.engines.node)) add("package_needs_another_node", `${k.replace(/^.*node_modules\//, "")} ${p.engines.node}, declared minimum ${floor}`);
  for (const [k, v] of Object.entries({ ...pkg.dependencies, ...pkg.devDependencies })) if (!/^\d+\.\d+\.\d+$/.test(v)) add("dependency_not_pinned", k);

  return {
    problems: problems.sort((a, b) => compare(a.code + a.detail, b.code + b.detail)), files: files.length, commands: Object.keys(commands).sort(compare),
    roles: { unused_services: services.filter((r) => !used.has(r) && !policy.includes(r)), without_profile: profiles.length ? specialists.filter((r) => !profiles.includes(r)) : null, without_policy: policy.length ? specialists.filter((r) => !policy.includes(r)) : null },
    area_dependencies: Object.fromEntries(Object.entries(areas).map(([k, v]) => [k, [...v].sort((a, b) => a - b)])), area_cycles: cycles(Object.fromEntries(Object.entries(areas).map(([k, v]) => [k, [...v].map(String)]))),
    contracts: lists(contracts, 1), shared_formats: lists(formats, 2), repeated_helpers: repeated, uses_sqlite: files.filter((f) => read(f).includes("node:sqlite")), schemas: Object.keys(ids).length, dependency_lock: sha256(read("package-lock.json")),
  };
}
