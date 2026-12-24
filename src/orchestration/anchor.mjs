// Where the rollback anchor lives. It must not go back in time together with the database, so it is outside every store.
import { mkdirSync } from "node:fs";
import path from "node:path";
import { fail } from "../lib/errors.mjs";
import { stateRoot } from "../lib/state-dir.mjs";

/** File in DSI_ANCHOR_DIR, or in a directory next to DSI_HOME. Never inside DSI_HOME or a Git checkout. */
export function anchorFile(name, env = process.env) {
  const home = stateRoot(env);
  // stateRoot also resolves links and refuses a checkout.
  const dir = stateRoot({ DSI_HOME: env.DSI_ANCHOR_DIR || `${home}-anchor` });
  const inside = (a, b) => !path.relative(a, b).startsWith("..") && !path.isAbsolute(path.relative(a, b));
  if (inside(home, dir) || inside(dir, home)) fail("refused", "anchor_inside_private_state");
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  return path.join(dir, `${name}.anchor.json`);
}
