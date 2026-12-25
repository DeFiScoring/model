// Private data lives outside every Git work tree. This is the only place that decides where.
import { existsSync, mkdirSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { fail } from "./errors.mjs";

export const STORES = Object.freeze(["research", "code-index", "attempts", "verified", "financial", "receipts", "tasks", "github", "authority", "runner"]);

/** Resolves symlinks of the deepest existing ancestor, so a link cannot hide a checkout. */
function real(dir) {
  let head = path.resolve(dir);
  const tail = [];
  while (!existsSync(head)) { tail.unshift(path.basename(head)); head = path.dirname(head); }
  return path.join(realpathSync(head), ...tail);
}

export function stateRoot(env = process.env) {
  const root = real(env.DSI_HOME || path.join(env.XDG_STATE_HOME || path.join(homedir(), ".local", "state"), "dsi"));
  for (let d = root; ; d = path.dirname(d)) {
    if (existsSync(path.join(d, ".git"))) fail("refused", "state_dir_inside_checkout");
    if (d === path.dirname(d)) return root;
  }
}

/** Returns a store directory, created with owner-only permissions. The blind store is never resolvable here. */
export function storeDir(name, env = process.env) {
  if (!STORES.includes(name)) fail("refused", "unknown_store", name === "blind" ? "the blind store is under separate custody" : "");
  const dir = path.join(stateRoot(env), name);
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  return dir;
}
