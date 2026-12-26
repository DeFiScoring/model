// Compares what the changed functions did before with what they do now, for inputs that no test uses. The difference says
// nothing about right or wrong. It shows a reviewer what else changed, which is where a hidden regression is found.
import { randomBytes } from "node:crypto";
import { compare } from "../../lib/canonical.mjs";
import { isVerifier, patched } from "../patch.mjs";
import { runScript, withReplica } from "../replica.mjs";

const LIMIT = Object.freeze({ calls: 12, inputs: 300, shown: 3, files: 6 });
const MARK = "@@dsi-probe ", CODE = /^(?!.*\.d\.ts$).+\.(?:mjs|js|mts|ts)$/;

// These functions are sent to the replica as text, so they use nothing from outside.
/* node:coverage disable */
function shim() {
  const seen = new Set();
  // A value counts when a copy through JSON is the same value. A function or an object with methods is not compared.
  const text = (v) => { try { const t = JSON.stringify(v, (k, x) => { if (x === undefined || typeof x === "function" || typeof x === "bigint" || typeof x === "symbol" || (typeof x === "number" && !Number.isFinite(x)) || (x && typeof x === "object" && ![Object.prototype, Array.prototype, null].includes(Object.getPrototypeOf(x)))) throw new Error("no"); return x; }); return t; } catch { return null; } };
  const wrap = (name, f) => (typeof f !== "function" || /^class\b/.test(Function.prototype.toString.call(f)) ? f : new Proxy(f, { apply(target, self, args) {
    const t = text(args), key = `${name} ${t}`;
    if (!seen.has(key)) { seen.add(key); process.stdout.write(`\n@@dsi-probe ${JSON.stringify({ name, args: t })}\n`); }
    return Reflect.apply(target, self, args);
  } }));
  // What cannot be recorded here is named, so that nobody takes it for compared: a class, a default export, a list of names.
  wrap.blind = (name, f) => { if (typeof f === "function" || (f && typeof f === "object" && Object.values(f).some((x) => typeof x === "function"))) process.stdout.write(`\n@@dsi-probe ${JSON.stringify({ name, args: null })}\n`); };
  return wrap;
}
function variants(value, words, depth = 0) {
  const out = [];
  if (typeof value === "string") out.push("", `${value}${value}`, ` ${value} `, value.toUpperCase(), `${value}\n${value}`, `${value}\r\n${value}\r\n`, `${value}"<&>'`, `"${value}","a ""b"""`, value.slice(1), value.slice(0, -1), ...words.filter((w) => typeof w === "string"));
  else if (typeof value === "number") out.push(0, 1, -value, value + 1, value - 1, value * 10 + 1, value / 2, 9007199254740991, ...words.filter((w) => typeof w === "number"));
  else if (typeof value === "boolean") out.push(!value);
  else if (Array.isArray(value)) {
    out.push([], [...value].reverse(), [...value, ...value], value.slice(1));
    // Equal keys show the order between equal elements.
    if (value.length > 1 && value.every((x) => x && typeof x === "object")) for (const k of Object.keys(value[0])) out.push(value.map((x) => ({ ...x, [k]: value[0][k] })), value.map((x) => ({ ...x, [k]: value[0][k] })).reverse());
    if (depth < 3) value.slice(0, 3).forEach((x, i) => { for (const v of variants(x, words, depth + 1)) out.push(value.with(i, v)); });
  } else if (value && typeof value === "object") for (const k of Object.keys(value).slice(0, 8)) {
    const { [k]: gone, ...rest } = value; out.push(rest, { ...value, [k]: null }); // eslint-disable-line no-unused-vars
    if (depth < 3) for (const v of variants(value[k], words, depth + 1)) out.push({ ...value, [k]: v });
  }
  return out;
}
async function compareAll({ calls, limit, before, after, seal }) {
  const show = (v) => { try { return JSON.stringify(v, (k, x) => (typeof x === "bigint" ? `${x}n` : x instanceof Map ? { map: [...x] } : x instanceof Set ? { set: [...x] } : x === undefined ? "undefined" : typeof x === "number" && !Number.isFinite(x) ? String(x) : x)) ?? "undefined"; } catch { return null; } };
  const ask = async (f, args) => {
    // Each call gets the same random numbers, so code that uses chance can be compared and the result can be repeated.
    let seed = 1; Math.random = () => { seed = (seed * 48271) % 2147483647; return seed / 2147483647; };
    const mine = structuredClone(args); let said, timer;
    try { said = `gives ${show(await Promise.race([f(...mine), new Promise((_, no) => { timer = setTimeout(() => no(Object.assign(new Error(""), { name: "no answer" })), 100); })]))}`; } catch (e) { said = `throws ${e?.name ?? "something"}${e?.code ? ` ${e.code}` : ""}${e?.message ? `: ${String(e.message).slice(0, 100)}` : ""}`; } finally { clearTimeout(timer); }
    return { said, touched: JSON.stringify(mine) !== JSON.stringify(args) };
  };
  const result = {};
  for (const { path, name, inputs, words } of calls) {
    const [old, now] = await Promise.all([before, after].map(async (d) => { try { return (await import(`./${d}/${path}`))[name]; } catch { return null; } }));
    const row = result[`${path}#${name}`] = { tried: 0, changed: [], refuses: [], touches: [] };
    if (typeof old !== "function" || typeof now !== "function") continue;
    const known = new Set(inputs), list = new Map();
    const all = inputs.map((t) => JSON.parse(t));
    for (const args of all) { for (const w of words.slice(0, 12)) list.set(JSON.stringify([...args, w]), [...args, w]); for (const [i, a] of args.entries()) for (const v of variants(a, words)) list.set(JSON.stringify(args.with(i, v)), args.with(i, v)); }
    for (const [key, args] of [...inputs.map((t) => [t, JSON.parse(t)]), ...[...list].slice(0, limit)]) {
      const a = await ask(old, args), again = await ask(old, args); if (a.said !== again.said) continue; // The old answer is not stable, so there is nothing to compare with.
      const b = await ask(now, args); row.tried += 1;
      const example = { input: key.slice(1, -1).slice(0, 160), before: a.said.slice(0, 160), after: b.said.slice(0, 160) };
      if (b.touched && !a.touched) row.touches.push(example);
      if (known.has(key) || a.said === b.said) continue;
      (a.said.startsWith("gives") && b.said.startsWith("throws") ? row.refuses : row.changed).push(example);
    }
  }
  process.stdout.write(`\n@@dsi-probe ${JSON.stringify({ seal, result })}\n`);
  process.exit(0);
}
/* node:coverage enable */

const rows = (out) => (out ?? "").split("\n").filter((l) => l.startsWith(MARK)).flatMap((l) => { try { return [JSON.parse(l.slice(MARK.length))]; } catch { return []; } });
const wrapped = (text) => [...text.matchAll(/^export\s+(?:async\s+)?(?:function\*?|const|let)\s+([\w$]+)/gm)].map((m) => m[1]);
/** Short strings and numbers of the old code. They often name a mode or a limit that a random input would never hit. */
const wordsOf = (text) => [...new Set([...text.matchAll(/["']([^"'\\\n]{1,24})["']/g)].map((m) => m[1]).filter((w) => !/^[./]|^node:/.test(w)))].slice(0, 12);

/**
 * @param run { name, tree, patch, tests } where tests are the files whose calls give the inputs
 * @returns { found: [{ path, text }], compared } `found` are questions. A function that could not be compared is one too: nobody knows what else changed
 */
export function behaviour({ name, tree, patch, tests }) {
  const after = patched(tree, patch), all = patch.files.filter((f) => CODE.test(f.path) && !isVerifier(f.path) && f.before_blob !== null), files = all.slice(0, LIMIT.files), found = [], calls = [];
  if (all.length > files.length) found.push({ path: all[LIMIT.files].path, text: `${all.length - files.length} changed files were not compared with the old code. Which cases did you check there besides the tests?` });
  for (const f of files) {
    const real = f.path.replace(/(\.[^.]+)$/, ".dsi-real$1"), base = `./${real.split("/").at(-1)}`;
    // One file of the finished patch is replaced by a stand-in that writes down each call.
    const recorded = new Map([...after, [real, f.after], [f.path, `import * as real from ${JSON.stringify(base)};\nconst wrap = (${shim})();\nexport * from ${JSON.stringify(base)};\n${wrapped(f.after).map((n) => [n, n]).map((m) => `const _${m[1]} = wrap(${JSON.stringify(m[1])}, real.${m[1]});\nexport { _${m[1]} as ${m[1]} };`).join("\n")}\nfor (const [name, f] of Object.entries(real)) if (![${wrapped(f.after).map((n) => JSON.stringify(n))}].includes(name)) wrap.blind(name, f);\n`]]);
    const blind = [], said = withReplica(name, recorded, (dir) => tests.flatMap((t) => rows(runScript(dir, t))));
    for (const fn of [...new Set(said.map((x) => x.name))].sort(compare)) {
      const inputs = [...new Set(said.filter((x) => x.name === fn && x.args !== null).map((x) => x.args))].slice(0, LIMIT.calls);
      if (inputs.length) calls.push({ path: f.path, name: fn, inputs, words: wordsOf(tree.files.get(f.path)) });
      if (said.some((x) => x.name === fn && x.args === null)) blind.push(fn);
    }
    // Also a file whose functions no test called by name, such as the methods of a default export.
    if (blind.length || !said.length) found.push({ path: f.path, text: `${blind.length ? blind.map((n) => `\`${n}\``).join(", ") : "This file"} could not be compared with the old code for each input of the tests. Which cases did you check besides the tests?` });
  }
  if (!calls.length) return { found, compared: 0 };
  // The names say nothing about old and new, and the seal cannot be guessed, so the tested code cannot answer in place of the comparison.
  const [seal, x, y] = Array.from({ length: 3 }, () => randomBytes(12).toString("hex"));
  const both = new Map([...[...tree.files].map(([p, t]) => [`r${x}/${p}`, t]), ...[...after].map(([p, t]) => [`r${y}/${p}`, t]), ["probe.mjs", `${variants}\nawait (${compareAll})(${JSON.stringify({ calls, limit: LIMIT.inputs, before: `r${x}`, after: `r${y}`, seal })});\n`]]);
  const said = rows(withReplica(name, both, (dir) => runScript(dir, "probe.mjs"))).filter((r) => r?.seal === seal), result = said.length === 1 ? said[0].result : null;
  if (!result || calls.some((c) => !result[`${c.path}#${c.name}`])) return { found: [...found, { path: null, text: "The comparison of the old and the new code did not finish. Which cases did you check besides the tests?" }], compared: 0 };
  let compared = 0;
  for (const [at, r] of Object.entries(result)) {
    const [path, fn] = at.split("#"); compared += r.tried;
    if (!r.tried) found.push({ path, text: `\`${fn}\` could not be compared with the old code, because its old answers are never the same. Which cases did you check besides the tests?` });
    const some = (list) => list.slice(0, LIMIT.shown).map((e) => `${fn}(${e.input}) ${e.before} before and ${e.after} now`).join("; ");
    if (r.touches.length) found.push({ path, text: `\`${fn}\` now changes the objects of its caller, for example with (${r.touches[0].input}).` });
    if (r.refuses.length) found.push({ path, text: `\`${fn}\` now fails for ${r.refuses.length} inputs that worked, and no test covers them: ${some(r.refuses)}.` });
    if (r.changed.length) found.push({ path, text: `\`${fn}\` gives another answer for ${r.changed.length} of ${r.tried} inputs, and no test covers them: ${some(r.changed)}.` });
  }
  return { found, compared };
}
