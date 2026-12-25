// As-of cache model over an injected key-value store. Outcomes are closed:
// hit, stale, miss, error and not_yet_known. An error is never a miss, and
// neither becomes a value. The key carries the as-of identity, so two answers
// for different times cannot collide.
import { canonical, digest } from "./lib/canonical.mjs";
import { instant, isInstant } from "./lib/evidence.mjs";
import { parse } from "./lib/rational.mjs";
import { STATUSES } from "./ledger.mjs";

const VALUED = new Set(["observed", "observed_zero"]);
export const cacheKey = ({ subject_id, cohort, policy }) => digest({ subject_id, cohort, policy });

export async function cachePut(store, id, reading, { now, freshSeconds, failureSeconds }) {
  const failure = !VALUED.has(reading.status);
  if (!STATUSES.includes(reading.status) && reading.status !== "stale") return { ok: false, reason: "bad_status" };
  if (failure && reading.value !== null) return { ok: false, reason: "failure_with_value" };
  if (!failure) { let v; try { v = parse(reading.value); } catch { return { ok: false, reason: "bad_value" }; } if ((v.n === 0n) !== (reading.status === "observed_zero")) return { ok: false, reason: "zero_status_mismatch" }; }
  if (!isInstant(reading.known_at)) return { ok: false, reason: "known_at_required" };
  if (!failure && !isInstant(reading.observed_at)) return { ok: false, reason: "observed_at_required" };
  if (instant(reading.known_at) > instant(now) || (reading.observed_at !== undefined && instant(reading.observed_at) > instant(reading.known_at))) return { ok: false, reason: "time_order" };
  // A value ages from when it was observed. Caching it again does not renew it.
  const fresh = failure ? instant(now) + 1000 * Math.min(freshSeconds, failureSeconds) : instant(reading.observed_at) + 1000 * freshSeconds;
  const entry = { v: 1, id: canonical(id), reading, fresh_until: fresh };
  try { await store.put(cacheKey(id), canonical({ entry, seal: digest(entry) })); return { ok: true }; } catch (e) { return { ok: false, reason: "store_error", error: e.message }; }
}
export async function cacheGet(store, id, { now, asOf }) {
  let text;
  try { text = await store.get(cacheKey(id)); } catch (e) { return { outcome: "error", reason: "store_error", error: e.message }; }
  if (text === null || text === undefined) return { outcome: "miss" };
  let box; try { box = JSON.parse(text); } catch { return { outcome: "error", reason: "corrupt" }; }
  if (!box?.entry || digest(box.entry) !== box.seal || box.entry.id !== canonical(id)) return { outcome: "error", reason: "corrupt" };
  const { reading, fresh_until } = box.entry;
  if (instant(reading.known_at) > instant(asOf)) return { outcome: "not_yet_known" };
  if (instant(now) >= fresh_until) return { outcome: "stale", last_known: reading };
  return { outcome: "hit", reading };
}
