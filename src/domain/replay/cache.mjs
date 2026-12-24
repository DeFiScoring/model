// As-of cache model over an injected key-value store. Outcomes are closed:
// hit, stale, miss, error and not_yet_known. An error is never a miss, and
// neither becomes a value. The key carries the as-of identity, so two answers
// for different times cannot collide.
import { canonical, digest } from "../lib/canonical.mjs";
import { instant } from "../lib/evidence.mjs";

const VALUED = new Set(["observed", "observed_zero"]);
export const cacheKey = ({ subject_id, cohort, policy }) => digest({ subject_id, cohort, policy });

export async function cachePut(store, id, reading, { now, freshSeconds, failureSeconds }) {
  const failure = !VALUED.has(reading.status);
  if (failure && reading.value !== null) return { ok: false, reason: "failure_with_value" };
  if (reading.status === "observed" && /^-?0+(\.0+)?$/.test(String(reading.value))) return { ok: false, reason: "unaffirmed_zero" };
  if (!failure && !reading.known_at) return { ok: false, reason: "known_at_required" };
  const entry = { v: 1, id: canonical(id), reading, fresh_until: instant(now) + 1000 * (failure ? Math.min(freshSeconds, failureSeconds) : freshSeconds) };
  try { await store.put(cacheKey(id), canonical({ entry, seal: digest(entry) })); return { ok: true }; } catch (e) { return { ok: false, reason: "store_error", error: e.message }; }
}
export async function cacheGet(store, id, { now, asOf }) {
  let text;
  try { text = await store.get(cacheKey(id)); } catch (e) { return { outcome: "error", reason: "store_error", error: e.message }; }
  if (text === null || text === undefined) return { outcome: "miss" };
  let box; try { box = JSON.parse(text); } catch { return { outcome: "error", reason: "corrupt" }; }
  if (!box?.entry || digest(box.entry) !== box.seal || box.entry.id !== canonical(id)) return { outcome: "error", reason: "corrupt" };
  const { reading, fresh_until } = box.entry;
  if (reading.known_at && instant(reading.known_at) > instant(asOf)) return { outcome: "not_yet_known" };
  if (instant(now) >= fresh_until) return { outcome: "stale", last_known: reading };
  return { outcome: "hit", reading };
}
