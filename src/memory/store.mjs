// Engineering memory: two separate stores. Attempts are unverified. Experience was reproduced and approved.
// lookup() reads experience only. Attempts have their own call and are always marked unverified.
import path from "node:path";
import { compare, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { utcMs } from "../intake/kit.mjs";
import { admitExperience, checkAttempt } from "./admission.mjs";
import { openJournal } from "./journal.mjs";

/**
 * attempts, verified: directories, storeDir("attempts") and storeDir("verified") in use. watermarks: a directory outside both.
 * impact: the shared map from src/knowledge/release/impact.mjs.
 * revocations: { sequence, withdrawn } read from the release store on every call. Without it, nothing is returned.
 */
export function openMemory({ attempts, verified, watermarks, impact, revocations, exclusion, faults }) {
  if (path.resolve(attempts) === path.resolve(verified)) fail("usage", "stores_must_be_separate");
  const tried = openJournal({ dir: attempts, watermark: path.join(watermarks, "attempts.json"), faults }), proven = openJournal({ dir: verified, watermark: path.join(watermarks, "verified.json"), faults });
  const node = (id) => `memory:${id}`;

  /** Loads the verified store, applies current revocations and registers every entry in the impact map. */
  function load() {
    const events = proven.entries(), now = typeof revocations === "function" ? revocations() : null;
    if (!now || !Number.isSafeInteger(now.sequence) || !Array.isArray(now.withdrawn)) fail("refused", "revocation_state_missing");
    // Entries and withdrawals carry the notice sequence they were made under. An older state than that is a rollback.
    if (events.some((e) => e.revocation_sequence > now.sequence)) fail("refused", "stale_revocation_state");
    const entries = new Map(), notes = [];
    for (const e of events) if (e.type === "admit") entries.set(e.experience.id, e); else notes.push(e);
    for (const e of entries.values()) {
      const x = e.experience;
      impact.register({ id: node(x.id), kind: "memory", parents: [...new Set([...x.parents, ...e.receipt_digests, e.decision_digest, ...(x.body.failed_attempts ?? []).map((a) => `attempt:${a}`)])] });
    }
    const changed = impact.withdraw([...now.withdrawn, ...notes.filter((n) => n.type === "withdraw").map((n) => n.input)]);
    return { entries, notes, now, changed };
  }

  /** Status of one entry as it was at one time. */
  function statusAt(e, state, time) {
    const x = e.experience, by = (type) => state.notes.find((n) => n.type === type && n.id === x.id && utcMs(n.at) <= time);
    if (by("revert")) return "reverted";
    if ([...state.entries.values()].some((o) => o.experience.supersedes === x.id && utcMs(o.at) <= time)) return "superseded";
    return utcMs(x.review_expires_at) <= time ? "review_expired" : "current";
  }

  return {
    recordAttempt(attempt) {
      checkAttempt(attempt, exclusion);
      const old = tried.entries().find((a) => a.id === attempt.id);
      if (old) return digest(old) === digest(attempt) ? { status: "duplicate" } : fail("refused", "attempt_changed", "attempts are append-only");
      tried.append(attempt);
      return { status: "recorded", trust: "unverified" };
    },
    /** Earlier tries with this symptom. They are leads, never evidence. */
    attempts: ({ fingerprint, as_of }) => tried.entries().filter((a) => a.fingerprint === fingerprint && utcMs(a.recorded_at) <= utcMs(as_of)).map((a) => ({ ...a, trust: "unverified" })),

    admit({ experience, receipts, decision, at }) {
      const ok = admitExperience({ experience, receipts, decision, exclusion, at }), state = load(), have = state.entries.get(experience.id);
      if (have) return digest(have.experience) === digest(experience) ? { status: "duplicate" } : fail("refused", "experience_changed", "a correction needs a new entry that supersedes the old one");
      if (experience.supersedes !== null && !state.entries.has(experience.supersedes)) fail("refused", "supersedes_unknown_entry");
      const known = new Set(tried.entries().map((a) => a.id));
      if ((experience.body.failed_attempts ?? []).some((a) => !known.has(a))) fail("refused", "unknown_attempt");
      const gone = new Set(state.now.withdrawn);
      if (experience.parents.some((p) => gone.has(p))) fail("refused", "input_withdrawn");
      proven.append({ type: "admit", at, revocation_sequence: state.now.sequence, ...ok });
      load();
      return { status: "admitted" };
    },
    /** A merge was undone. The entry stays as history, because the reason is itself a lesson. */
    revert({ id, reverted_by, reason, at }) {
      const s = load();
      if (!s.entries.has(id) || !/^[0-9a-f]{40}$/.test(reverted_by) || !reason || Number.isNaN(utcMs(at))) fail("refused", "memory_malformed", "revert");
      proven.append({ type: "revert", id, reverted_by, reason, at, revocation_sequence: s.now.sequence });
    },
    /** Withdraws one input: a record, a receipt, an attempt or a whole entry. Returns what became unusable. */
    withdraw({ input, reason, at }) {
      const s = load();
      if (typeof input !== "string" || !input || !reason || Number.isNaN(utcMs(at))) fail("refused", "memory_malformed", "withdrawal");
      proven.append({ type: "withdraw", input, reason, at, revocation_sequence: s.now.sequence });
      return load().changed;
    },
    /** Applies new revocations to everything derived and returns the memories and plans that changed. */
    refresh: () => load().changed,

    /**
     * hits are current experience. history holds superseded, reverted and expired entries, which must not be applied.
     * One symptom can have several causes. Then ambiguous is true, and the caller has to tell them apart.
     *
     * replay: { task_id, base_sha } asks as of the past. The entry that holds the answer to that task is left out.
     */
    lookup({ fingerprint, kind, as_of, repo, environment = null, replay = null }) {
      const time = utcMs(as_of);
      if (Number.isNaN(time)) fail("usage", "as_of_required");
      const state = load(), hits = [], history = [];
      let withheld = 0;
      for (const e of [...state.entries.values()].sort((a, b) => compare(a.experience.id, b.experience.id))) {
        const x = e.experience;
        if ((fingerprint !== undefined && x.body.fingerprint !== fingerprint) || (kind !== undefined && x.kind !== kind) || (repo !== undefined && x.repo !== repo)) continue;
        // Later knowledge is not mentioned, because even its existence is a hint.
        if (utcMs(e.at) > time || utcMs(x.valid_from) > time) continue;
        if (!impact.isLive(node(x.id)) || impact.withdrawn().includes(node(x.id))) { withheld++; continue; }
        if (replay && (x.task_id === replay.task_id || x.body.pre_fix_sha === replay.base_sha)) continue;
        const status = statusAt(e, state, time), note = state.notes.find((n) => n.type === "revert" && n.id === x.id && utcMs(n.at) <= time);
        const out = { id: x.id, node: node(x.id), kind: x.kind, status, trust: "reviewed", admitted_at: e.at, scope: x.scope, counterevidence: x.counterevidence, body: x.body, receipt_digests: e.receipt_digests, decision_digest: e.decision_digest, environment_matches: environment === null || x.kind !== "repair" ? null : digest(environment) === digest(x.body.environment), ...(note ? { reverted: { by: note.reverted_by, reason: note.reason } } : {}) };
        (status === "current" ? hits : history).push(out);
      }
      const causes = new Set(hits.filter((h) => h.kind === "repair").map((h) => h.body.cause.id));
      return { hits, history, withheld, ambiguous: causes.size > 1, revocation_sequence: state.now.sequence };
    },
  };
}
/** The revocation state of a release store, in the form that openMemory() reads. */
export const revocationsOf = (store) => () => ({ sequence: store.status().notice?.sequence, withdrawn: store.revoked() });
