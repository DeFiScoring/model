// Chooses exactly one profile for a kind of work, or abstains.
import { readFileSync } from "node:fs";
import { fail } from "../lib/errors.mjs";

const doc = JSON.parse(readFileSync(new URL("./profiles.v1.json", import.meta.url), "utf8"));
export const PROFILES = Object.freeze(doc.profiles);
const byWork = new Map(Object.entries(PROFILES).flatMap(([id, p]) => p.work.map((w) => [w, id])));

/** The profile for a kind of work. Unknown work is an abstention. It is never sent to the nearest profile. */
export function profileFor(work, mode) {
  const id = byWork.get(work) ?? fail("abstained", "unsupported_specialty");
  if (mode === "write" && !PROFILES[id].may_write) fail("refused", "profile_cannot_write", id);
  return id;
}
export const mayReview = (role, kind) => Object.hasOwn(PROFILES, role) && PROFILES[role].reviews.includes(kind);
