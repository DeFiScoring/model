// Runs one pinned website module under the limits in launch.mjs. Error text is
// dropped, because it can repeat input rows. The module refuses with a plain
// Error; any other type means that it broke, which is not a refusal.
import { pathToFileURL } from "node:url";

const [root, file] = process.argv.slice(2), { run } = await import(`${pathToFileURL(root).href}/${file}`);
let text = "";
for await (const c of process.stdin.setEncoding("utf8")) text += c;
const out = JSON.parse(text).map(({ csv, decision }) => {
  try { return { ok: run(csv, decision) }; } catch (e) { return e.constructor !== Error ? { crashed: true } : { refused: true, repeats_input: /private-marker/.test(String(e.message)) }; }
});
// JSON has no NaN or Infinity, so they are named.
process.stdout.write(JSON.stringify(out, (_, v) => (typeof v === "number" && !Number.isFinite(v) ? { nonfinite: String(v) } : v)));
