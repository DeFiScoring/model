import path from "node:path";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { readSwitch, setSwitch } from "./kill-switch.mjs";

export const name = "inference";
export const summary = "Emergency stop for local inference: inference status|stop|enable";
export const switchFile = (env) => path.join(storeDir("attempts", env), "inference.switch");

export function run(argv, io) {
  const { positionals: [action, ...rest] } = parseArgs({ args: argv, allowPositionals: true });
  if (rest.length || !["status", "stop", "enable"].includes(action)) fail("usage", "unknown_action", "status, stop or enable");
  const file = switchFile();
  if (action !== "status") setSwitch(file, action === "stop" ? "stopped" : "enabled");
  io.out(`${readSwitch(file)}\n`);
  return EXIT.ok;
}
