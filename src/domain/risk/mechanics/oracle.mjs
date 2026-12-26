// Prices as a protocol sees them: with an age, a source and sometimes a chain
// of feeds. See METHODS["oracle-reading"].
import { FixedError } from "../../lending/fixed.mjs";
import { compare } from "../../replay/lib/canonical.mjs";

const need = (ok, code) => { if (!ok) throw new FixedError(code); };
/** rounds: [{ round, answer: bigint, updated_at: seconds }]. The reading that a contract gets at `at`. */
export function reading(rounds, { at, max_age }) {
  need(Number.isSafeInteger(at) && Number.isSafeInteger(max_age) && max_age >= 0, "time_and_age_required"); need(new Set(rounds.map((r) => r.round)).size === rounds.length, "round_listed_twice");
  const seen = rounds.filter((r) => r.updated_at <= at).sort((a, b) => a.round - b.round), last = seen.at(-1);
  if (!last) return { state: "none", reason: "no_round_yet" }; if (last.answer <= 0n) return { state: "invalid", reason: "not_positive", round: last.round };
  if (seen.some((r) => r.updated_at > last.updated_at)) return { state: "invalid", reason: "time_went_back", round: last.round };
  const age = at - last.updated_at; return { state: age > max_age ? "stale" : "fresh", round: last.round, answer: last.answer, age };
}
/**
 * A price made of several: legs [{ id, upstream, decimals, reading, inverse? }].
 * It is as old as its oldest leg and fails with any of them. Legs with one upstream are one dependency.
 */
export function composed(legs, decimals) {
  need(legs.length > 0 && Number.isInteger(decimals) && decimals >= 0 && decimals <= 36, "bad_legs"); let n = 10n ** BigInt(decimals), d = 1n;
  const bad = legs.filter((l) => l.reading.state !== "fresh").map((l) => ({ id: l.id, state: l.reading.state })), upstreams = [...new Set(legs.map((l) => l.upstream ?? `unknown:${l.id}`))].sort(compare);
  if (legs.some((l) => !["fresh", "stale"].includes(l.reading.state))) return { state: "unusable", failed: bad, upstreams };
  for (const l of legs) { const s = 10n ** BigInt(l.decimals); if (l.inverse) { n *= s; d *= l.reading.answer; } else { n *= l.reading.answer; d *= s; } }
  const answer = n / d; return { state: answer <= 0n ? "unusable" : bad.length ? "stale" : "fresh", answer, age: Math.max(...legs.map((l) => l.reading.age)), failed: bad, upstreams };
}
/** Accounts that a late price hides or invents. `eligible(account, price)` is the protocol's own test: true, false, or null when it cannot tell. */
export function delayEffect(accounts, eligible, { seen, market }) {
  const out = { hidden: [], premature: [], both: [], undetermined: [] }; for (const a of accounts) { const now = eligible(a, market), then = eligible(a, seen); if (![now, then].every((x) => typeof x === "boolean")) out.undetermined.push(a.id); else if (now && then) out.both.push(a.id); else if (now) out.hidden.push(a.id); else if (then) out.premature.push(a.id); } return out;
}
