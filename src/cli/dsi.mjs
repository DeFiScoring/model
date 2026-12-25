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

export async function main(argv, io = { out: (s) => process.stdout.write(s), err: (s) => process.stderr.write(s) }) {
  try {
    const commands = await loadCommands();
    const [name, ...rest] = argv;
    if (!name || name === "help" || name === "--help") {
      io.out(`dsi <command>\n\n${[...commands.values()].map((c) => `  ${c.name.padEnd(14)}${c.summary}`).join("\n")}\n`);
      return name ? EXIT.ok : EXIT.usage;
    }
    if (!commands.has(name)) { io.err(`unknown command: ${name}\n`); return EXIT.usage; }
    return (await commands.get(name).run(rest, io)) ?? EXIT.internal;
  } catch (e) {
    if (e instanceof DsiError) { io.err(`${e.kind}: ${e.message}\n`); return e.exit; }
    if (typeof e?.code === "string" && e.code.startsWith("ERR_PARSE_ARGS")) { io.err(`usage: ${e.message}\n`); return EXIT.usage; }
    io.err(`internal: ${e?.stack ?? e}\n`);
    return EXIT.internal;
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === realpathSync(process.argv[1])) process.exitCode = await main(process.argv.slice(2));
