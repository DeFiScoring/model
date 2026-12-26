#!/usr/bin/env node
// Entry point. A module adds a command by placing `command.mjs` in its own directory under src/,
// exporting { name, summary, run(argv, io) }. There is no central list to edit.
import { globSync, realpathSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { DsiError, EXIT } from "../lib/errors.mjs";

const src = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

export async function loadCommands(root = src) {
  const commands = new Map();
  for (const file of globSync("**/command.mjs", { cwd: root }).sort()) {
    const mod = await import(pathToFileURL(path.join(root, file)));
    if (typeof mod.name !== "string" || typeof mod.run !== "function" || commands.has(mod.name)) throw new Error(`invalid or duplicate command in ${file}`);
    commands.set(mod.name, mod);
  }
  return commands;
}

/** Command names that a mistyped one may mean: the same start, or at most two letters changed. */
export function similar(name, names) {
  const distance = (a, b) => { let row = [...Array(b.length + 1).keys()]; for (let i = 1; i <= a.length; i++) { const next = [i]; for (let j = 1; j <= b.length; j++) next.push(Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1))); row = next; } return row[b.length]; };
  return typeof name === "string" && name.length > 1 && name.length <= 40 ? names.filter((n) => n.startsWith(name) || distance(name, n) <= Math.min(2, n.length - 3)) : [];
}
const ORDINARY = /^-{0,2}[a-z]{1,20}(?:-[a-z]{1,20}){0,4}(?: <value>)?$/;
/** Somebody can type a key in the wrong place. So a parser message is shown only when everything it quotes is an ordinary name. */
const plain = (message) => { const text = message.split(". To specify a positional")[0], parts = text.split("'"); return parts.length % 2 && parts.every((v, i) => i % 2 === 0 || v.split(", ").every((x) => ORDINARY.test(x) || /^-[a-z]$/i.test(x))) ? text : "an option or argument is not valid. Its text is not shown, because it can hold a key"; };
/** The summary of one command with one form of use on each line. */
const usage = (c) => { const at = c.summary.indexOf(": "); return `dsi ${c.name}\n\n${at < 0 ? c.summary : `${c.summary.slice(0, at)}\n\n${c.summary.slice(at + 2).split(" | ").map((l) => `  ${l}`).join("\n")}`}\n`; };

export async function main(argv, io = { out: (s) => process.stdout.write(s), err: (s) => process.stderr.write(s) }) {
  try {
    const commands = await loadCommands();
    const [name, ...rest] = argv;
    const unknown = (n) => { const near = similar(n, [...commands.keys()]); io.err(`unknown command: ${ORDINARY.test(n) ? n : "(not shown)"}\n${near.length ? `did you mean: ${near.join(", ")}\n` : ""}run "dsi help" for the list\n`); return EXIT.usage; };
    if (name === "help" && rest.length) { const c = commands.get(rest[0]); if (!c) return unknown(rest[0]); io.out(usage(c)); return EXIT.ok; }
    if (!name || name === "help" || name === "--help") {
      io.out(`dsi <command>\n\n${[...commands.values()].map((c) => `  ${c.name.padEnd(14)}${c.summary}`).join("\n")}\n\ndsi help <command> shows one command\n`);
      return name ? EXIT.ok : EXIT.usage;
    }
    if (!commands.has(name)) return unknown(name);
    // Only as the single argument. After other words it can belong to the command.
    if (rest.length === 1 && rest[0] === "--help") { io.out(usage(commands.get(name))); return EXIT.ok; }
    return (await commands.get(name).run(rest, io)) ?? EXIT.internal;
  } catch (e) {
    if (e instanceof DsiError) { io.err(`${e.kind}: ${e.message}\n`); return e.exit; }
    if (typeof e?.code === "string" && e.code.startsWith("ERR_PARSE_ARGS")) { io.err(`usage: ${plain(e.message)}\n`); return EXIT.usage; }
    io.err(`internal: ${e?.stack ?? e}\n`);
    return EXIT.internal;
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === realpathSync(process.argv[1])) process.exitCode = await main(process.argv.slice(2));
