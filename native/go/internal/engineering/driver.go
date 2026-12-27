package engineering

// The code under repair is JavaScript or TypeScript, and only its own runtime can call it. The texts in this file are the whole driver
// for that. They run nowhere else: inside the isolated copy, without network, writes or processes. They call functions and write down
// the answers. Go chooses the inputs, compares the answers and judges.

// driverAnswers writes an answer as text. The recorder and the caller share it, so that their answers can be compared.
const driverAnswers = `() => {
  const show = (v) => { try { return JSON.stringify(v, (k, x) => (typeof x === "bigint" ? x + "n" : x instanceof Map ? { map: [...x] } : x instanceof Set ? { set: [...x] } : x === undefined ? "undefined" : typeof x === "number" && !Number.isFinite(x) ? String(x) : x)) ?? "undefined"; } catch { return null; } };
  return { gives: (v) => "gives " + show(v), throws: (e) => "throws " + (e?.name ?? "something") + (e?.code ? " " + e.code : "") + (e?.message ? ": " + String(e.message).slice(0, 100) : "") };
}`

// driverRecorder stands in for a changed file while its tests run, and notes each call. Only arguments that a copy through JSON keeps
// are noted. Exports that it cannot wrap are named, so that nobody takes them for compared: a class, a default export, a list of names.
const driverRecorder = `(({ gives, throws }) => {
  const seen = new Set(), many = new Map(), tell = (x) => process.stdout.write("\n@@dsi-probe " + JSON.stringify(x) + "\n");
  const text = (v) => { try { return JSON.stringify(v, (k, x) => { if (["undefined", "function", "bigint", "symbol"].includes(typeof x) || (typeof x === "number" && !Number.isFinite(x)) || (x && typeof x === "object" && ![Object.prototype, Array.prototype, null].includes(Object.getPrototypeOf(x)))) throw new Error("no"); return x; }); } catch { return null; } };
  const wrap = (name, f) => (typeof f !== "function" || /^class\b/.test(Function.prototype.toString.call(f)) ? f : new Proxy(f, { apply(target, self, args) {
    const t = text(args), key = name + " " + t;
    if (!seen.has(key)) { seen.add(key); tell({ name, args: t }); }
    const note = (said) => { const k = key + " " + said, n = many.get(key) ?? 0; if (t === null || seen.has(k) || n > 1) return; seen.add(k); many.set(key, n + 1); tell({ name, args: t, said }); };
    let r; try { r = Reflect.apply(target, self, args); } catch (e) { note(throws(e)); throw e; }
    if (typeof r?.then === "function") r.then((v) => note(gives(v)), (e) => note(throws(e))); else note(gives(r));
    return r;
  } }));
  wrap.blind = (name, f) => { if (typeof f === "function" || (f && typeof f === "object" && Object.values(f).some((x) => typeof x === "function"))) tell({ name, args: null }); };
  return wrap;
})`

// driverCaller calls the old function twice and the new one once for each input. Each call gets the same random numbers, so code that
// uses chance can be compared. A late answer ends after 100 ms. A long answer is cut, and its digest stands for the rest.
const driverCaller = `
import { createHash } from "node:crypto";
const short = (s) => (s.length > 160 ? s.slice(0, 160) + "#" + createHash("sha256").update(s).digest("hex") : s);
const load = async (file, name) => { try { return (await import(file))[name]; } catch { return null; } };
const ask = async (f, input) => {
  let seed = 1; Math.random = () => { seed = (seed * 48271) % 2147483647; return seed / 2147483647; };
  const args = JSON.parse(input), mine = structuredClone(args); let said, timer;
  try { said = gives(await Promise.race([f(...mine), new Promise((_, no) => { timer = setTimeout(() => no(Object.assign(new Error(""), { name: "no answer" })), 100); })])); } catch (e) { said = throws(e); } finally { clearTimeout(timer); }
  return { said: short(said), touched: JSON.stringify(mine) !== JSON.stringify(args) };
};
const answers = [];
for (const { name, old, now, inputs } of calls) {
  const [a, b] = await Promise.all([load(old, name), load(now, name)]), rows = [];
  if (typeof a === "function" && typeof b === "function") for (const i of inputs) rows.push([await ask(a, i), await ask(a, i), await ask(b, i)]);
  answers.push(rows);
}
process.stdout.write("\n@@dsi-probe " + JSON.stringify({ seal, answers }) + "\n");
process.exit(0);
`
