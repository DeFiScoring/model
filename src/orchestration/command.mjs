import path from "node:path";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { pretty } from "../lib/canonical.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { anchorFile } from "./anchor.mjs";
import { PROFILES, profileFor } from "./profiles.mjs";

export const name = "tasks";
export const summary = "Task state: tasks list|show ID|cancel ID --actor ID|profile WORK [--write]";

export async function run(argv, io) {
  const { values: v, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { actor: { type: "string" }, write: { type: "boolean" } } });
  const [action, id] = positionals;
  if (!["list", "show", "cancel", "profile"].includes(action)) fail("usage", "unknown_action", "list, show, cancel or profile");
  if (action !== "list" && !id) fail("usage", "argument_required");
  if (action === "profile") {
    const p = profileFor(id, v.write ? "write" : "read-only");
    io.out(pretty({ profile: p, ...PROFILES[p] }));
    return EXIT.ok;
  }
  // Loaded here because node:sqlite prints a notice, which other commands should not show.
  const { TaskStore } = await import("./store.mjs");
  const store = new TaskStore(path.join(storeDir("tasks"), "tasks.sqlite"), { anchor: anchorFile("tasks") });
  try {
    if (action === "list") io.out(pretty({ rolled_back: store.rollback(), tasks: store.list().map((t) => ({ id: t.id, state: t.state, profile: t.profile, reason: t.terminal_reason })) }));
    else if (action === "show") io.out(pretty({ rolled_back: store.rollback(), task: store.get(id), candidate: store.candidate(id)?.digest ?? null, reviews: store.reviews(id), events: store.events(id) }));
    else io.out(pretty(store.cancel(id, { id: v.actor ?? fail("usage", "actor_required"), role: "human-owner", kind: "human" }, new Date().toISOString())));
    return EXIT.ok;
  } finally { store.close(); }
}
