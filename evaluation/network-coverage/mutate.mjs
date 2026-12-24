// Breaks the reference on purpose, one change at a time, and runs its tests.
// A survivor is a change that no test notices.
//
//   node evaluation/network-coverage/mutate.mjs
import { spawn } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { availableParallelism, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const S = "snapshot.mjs", C = "coverage.mjs", A = "verification/aave.mjs", H = "verification/history.mjs";
/** [class, file, original text, changed text]. The original must occur exactly once. */
export const MUTATIONS = Object.freeze([
  ["input", S, "(?:0|[1-9]\\d{0,39})", "(?:\\d{0,39})"], ["input", S, 'refuse("duplicate_observation"', 'void ("duplicate_observation"'], ["input", S, 'refuse("network_has_two_families"', 'void ("network_has_two_families"'], ["input", S, 'refuse("missing_needs_reason"', 'void ("missing_needs_reason"'], ["input", S, 'refuse("claim_needs_underlying"', 'void ("claim_needs_underlying"'], ["input", S, 'refuse("unknown_field"', 'void ("unknown_field"'], ["input", C, 'refuse("unknown_query_field")', "void 0"], ["input", S, "typeof x.raw_sha256 !== \"string\" ||", ""], ["input", S, "|| new Date(ms).toISOString() !== v.replace(\"Z\", \".000Z\")", ""],
  ["time", S, "r.known <= by", "true"], ["time", S, "r.effective <= at &&", ""], ["time", S, "at - r.effective > max_age_s", "at - r.effective >= max_age_s"], ["time", S, "at - r.effective > max_age_s", "false"], ["time", S, "|| a.revision - b.revision", ""], ["time", S, "|| a.effective - b.effective", ""], ["time", S, "if (known < effective)", "if (false)"], ["time", S, "if (known < src.retrieved)", "if (false)"], ["time", S, "if (by < at)", "if (false)"],
  ["denominator", C, "if (total === 0n)", "if (false)"], ["denominator", C, "if (missing.length) return { ...", "if (false) return { ..."], ["denominator", C, 'if (!rows.length)', "if (false)"], ["denominator", C, 'name !== "all" && unclassified.length', "false"], ["denominator", C, "!CLAIMS.includes(r.class)", "true"], ["denominator", C, "NATIVE.includes(r.class)", 'r.class === "native_l1"'],
  ["arithmetic", C, "twice > d ||", "twice >= d ||"], ["arithmetic", C, "&& q % 2n === 1n", "&& false"], ["arithmetic", C, "got + unknown", "got"], ["arithmetic", C, "|| s.fams.has(r.family)", ""], ["arithmetic", C, "const g = gcd(n, d) || 1n", "const g = 1n"],
  ["ranking", C, "ranked[top_n].cap === last", "false"], ["ranking", C, "ranked.length > top_n &&", "true &&"], ["ranking", C, "x.cap > floor", "x.cap >= floor"], ["ranking", C, "|| x.cap !== group.cap", ""], ["ranking", C, "|| group.low < floor", "|| true"], ["ranking", C, "if (x.cap < group.low)", "if (false)"], ["ranking", C, "a.cap > b.cap ? -1 : 1))", "a.cap > b.cap ? 1 : -1))"], ["ranking", C, "if (rows.length < top_n)", "if (false)"],
  ["policy", C, "admits_network: false", "admits_network: true"], ["policy", C, 'used.every((s) => s.rights === "synthetic" || s.rights === "public")', "true"],
  ["rounding", A, "(word(a * b) + d - 1n) / d", "word(a * b) / d"], ["rounding", A, "word(a * b + d / 2n) / d", "word(a * b) / d"], ["rounding", A, "(directed ? up : half)(l.scaled", "(directed ? half : half)(l.scaled"], ["rounding", A, "(directed ? up : down)(b", "(directed ? down : down)(b"], ["rounding", A, "(directed ? down : half)(l.scaled", "(directed ? half : half)(l.scaled"], ["rounding", A, "directed ? half(weighted, WAD, debt) / BPS :", "false ? 0n :"],
  ["boundary", A, "hf < WAD", "hf <= WAD"], ["boundary", A, "(l.lt === 0 && !countsZero)", "false"], ["boundary", A, "l.enabled === false ||", ""], ["boundary", A, "|| x >= LIMIT", ""], ["boundary", A, "|| l.price <= 0n", ""], ["boundary", A, "at - p.observed > max_age_s", "at - p.observed >= max_age_s"], ["boundary", A, "p.known > at ||", ""], ["boundary", A, "![p.observed, p.known].every(Number.isSafeInteger)", "false"], ["boundary", A, "p.known < p.observed ?", "false ?"],
  ["history", H, "h.number > head ? null : source(h.number)", "source(h.number)"], ["history", H, "first <= finalized", "first < finalized"], ["history", H, "if (h.number <= head && !now)", "if (false)"], ["history", H, "d.known <= by", "true"], ["history", H, "values.size > 1", "false"], ["history", H, "new Set(order).size !== order.length", "false"], ["history", H, "steps.some((v) => v.size > 1)", "false"], ["history", H, "numbered.length || steps", "steps"],
]);

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const root = fileURLToPath(new URL("../..", import.meta.url)), base = mkdtempSync(join(tmpdir(), "dsi-mutate-")), result = {}, todo = MUTATIONS.entries();
  const { DSI_WEBSITE_REPO: _, ...env } = process.env;
  const run = (cwd) => new Promise((done, fail) => { spawn(process.execPath, ["--import", "./test/support/no-network.mjs", "--test", "test/evaluation/network-coverage/*.test.mjs"], { cwd, env, stdio: "ignore", timeout: 120_000 }).on("error", fail).on("exit", done); });
  const worker = async (_x, n) => {
    const dir = join(base, String(n));
    for (const p of ["src", "contracts", "evaluation/network-coverage", "test/support", "test/evaluation/network-coverage", "docs/network-coverage", "package.json"]) cpSync(join(root, p), join(dir, p), { recursive: true });
    symlinkSync(join(root, "node_modules"), join(dir, "node_modules"));
    if (await run(dir) !== 0) throw new Error("the unchanged tests fail");
    for (const [i, [kind, file, from, to]] of todo) { // the workers share one iterator
      const path = join(dir, "evaluation/network-coverage", file), text = readFileSync(path, "utf8");
      if (text.split(from).length !== 2) throw new Error(`text must occur once: ${from}`);
      writeFileSync(path, text.replace(from, () => to)); const code = await run(dir); writeFileSync(path, text);
      if (code === null) throw new Error(`no verdict: ${from}`); // stopped by the time limit, which is not a catch
      result[i] = { kind, caught: code !== 0, change: `${file}: ${from} -> ${to}` };
    }
  };
  try { await Promise.all(Array.from({ length: Math.max(1, Math.min(4, availableParallelism() - 1)) }, worker)); } finally { rmSync(base, { recursive: true, force: true }); }
  const all = Object.values(result), report = {};
  for (const r of all) { const k = (report[r.kind] ??= { made: 0, caught: 0, survived: [] }); k.made++; if (r.caught) k.caught++; else k.survived.push(r.change); }
  console.log(JSON.stringify(report, null, 2)); process.exitCode = all.length === MUTATIONS.length && all.every((r) => r.caught) ? 0 : 1;
}
