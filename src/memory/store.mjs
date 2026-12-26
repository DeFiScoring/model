// Engineering memory: two separate stores. Attempts are unverified. Experience was reproduced and approved.
// lookup() reads experience only. Attempts have their own call and are always marked unverified.
import path from "node:path";
import { compare, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { utcMs } from "../intake/kit.mjs";
import { admitExperience, checkAttempt, nodeOf, nowExcluded } from "./admission.mjs";
import { openJournal } from "./journal.mjs";

/** One digest or commit has one spelling here: lower case and without "sha256:". Spaces around an ID never count. */
const plain = (id) => nodeOf(id.trim().replace(/^(?:sha256:)?([0-9a-f]{64}|[0-9a-f]{40})$/i, (_, hex) => hex.toLowerCase()).replace(/@([0-9a-f]{40})$/i, (x) => x.toLowerCase()));

/**
 * attempts, verified: directories, storeDir("attempts") and storeDir("verified") in use. watermarks: a directory outside both.
 * impact: the shared map from src/knowledge/release/impact.mjs.
 * now: the clock that dates entries and attempts. Both count from the day they were written down, whatever date they state.
 * authenticate: checks who made a decision, see decisionFrom(). Without it the store can be read, and admits nothing.
 * simulated: true admits without the check, for tests. Such an entry has the trust "simulated" and is never advice.
 * revocations: { sequence, withdrawn } read from the release store on every call. Without it, nothing is returned.
 */
export function openMemory({ attempts, verified, watermarks, impact, revocations, exclusion, authenticate = null, simulated = false, faults, now: clock = () => Date.now() }) {
  if (path.resolve(attempts) === path.resolve(verified)) fail("usage", "stores_must_be_separate");
  const tried = openJournal({ dir: attempts, watermark: path.join(watermarks, "attempts.json"), faults }), proven = openJournal({ dir: verified, watermark: path.join(watermarks, "verified.json"), faults });
  const cited = (x) => (x.body.citations ?? []).flatMap((c) => (c.kind === "document" ? [c.source_id, c.object_digest, c.text_digest] : [`${c.repo}@${c.commit}`, c.span_sha256]));
  /** What an entry or an attempt states about its origin: the task, the symptom, the commits, the patch and the fixture. */
  const stated = (x, b = x.body) => [`task:${x.task_id}`, b.fingerprint, b.patch_digest, b.fixture_digest, b.subject_digest, ...[b.pre_fix_sha, b.post_fix_sha].flatMap((sha) => (sha ? [sha, `${x.repo}@${sha}`] : []))].filter(Boolean);
  /** Everything that an entry rests on. Withdrawing any of it ends the entry. */
  const inputsOf = ({ experience: x, receipt_digests, decision_digest }) => [...new Set([...x.parents.map(nodeOf), ...receipt_digests, decision_digest, ...cited(x), ...stated(x), ...(x.body.failed_attempts ?? []).map(nodeOf)])];
  /** When an entry became known: the day it was written down, or its stated admission date when that is later. */
  const knownAt = (e) => Math.max(utcMs(e.at), e.logged_at === undefined ? -Infinity : utcMs(e.logged_at));

  /** Loads the verified store, applies current revocations and registers every entry in the impact map. */
  function load() {
    const events = proven.entries(), now = typeof revocations === "function" ? revocations() : null;
    if (!now || !Number.isSafeInteger(now.sequence) || !Array.isArray(now.withdrawn)) fail("refused", "revocation_state_missing");
    // Entries and withdrawals carry the notice sequence they were made under. An older state than that is a rollback.
    if (events.some((e) => e.revocation_sequence > now.sequence)) fail("refused", "stale_revocation_state");
    const entries = new Map(), notes = [];
    for (const e of events) if (e.type === "admit") entries.set(e.experience.id, e); else notes.push(e);
    const attempted = tried.entries().map((e) => e.attempt);
    for (const a of attempted) impact.register({ id: nodeOf(a.id), kind: "memory", parents: [...new Set([...a.parents.map(nodeOf), ...(a.receipt_digest ? [a.receipt_digest] : []), ...stated(a, a)])] });
    for (const e of entries.values()) impact.register({ id: nodeOf(e.experience.id), kind: "memory", parents: inputsOf(e) });
    const gone = new Set([...now.withdrawn, ...notes.filter((n) => n.type === "withdraw").map((n) => n.input)].map(plain)), changed = impact.withdraw([...gone]);
    const live = (id) => impact.isLive(id) && !gone.has(id) && !impact.withdrawn().includes(id);
    return { entries, notes, now, changed, live, attempted: new Set(attempted.map((a) => a.id)) };
  }

  /** Status of every entry as it was at one time. An entry that builds on a changed one has to be proven again. */
  function statusesAt(state, time) {
    const all = [...state.entries.values()], out = new Map(), children = new Map(), queue = [];
    for (const n of state.notes) if (n.type === "revert" && utcMs(n.at) <= time) out.set(n.id, "reverted");
    for (const e of all) if (e.experience.supersedes !== null && knownAt(e) <= time && !out.has(e.experience.supersedes)) out.set(e.experience.supersedes, "superseded");
    // A correction may name the entry that it replaces. That one alone does not count against it.
    for (const { experience: x } of all) for (const p of x.parents) if (p !== x.supersedes) children.set(p, [...(children.get(p) ?? []), x.id]);
    queue.push(...out.keys());
    while (queue.length) for (const c of children.get(queue.pop()) ?? []) if (!out.has(c)) { out.set(c, "parent_changed"); queue.push(c); }
    for (const { experience: x } of all) if (!out.has(x.id)) out.set(x.id, utcMs(x.review_expires_at) <= time ? "review_expired" : "current");
    return out;
  }

  /** Everything that holds the answer to a replayed task: its own entries and attempts, and all that replaced or was derived from them. */
  function answerOf(state, { task_id, base_sha }) {
    if (typeof task_id !== "string" || !task_id || !/^[0-9a-f]{40}$/.test(base_sha)) fail("usage", "replay_task_malformed", "task_id and base_sha");
    const madeIn = (x) => [x.body.patch_digest, x.body.fixture_digest, x.body.post_fix_sha, x.body.subject_digest], all = [
      ...[...state.entries.values()].map(({ experience: x, receipt_digests, decision_digest }) => ({ id: x.id, own: x.task_id === task_id || x.body.pre_fix_sha === base_sha, from: [x.supersedes, ...x.parents, ...(x.body.failed_attempts ?? []), ...madeIn(x)], gives: [...receipt_digests, decision_digest, ...madeIn(x)] })),
      ...tried.entries().map(({ attempt: a }) => ({ id: a.id, own: a.task_id === task_id || a.pre_fix_sha === base_sha, from: [...a.parents, a.receipt_digest, a.patch_digest], gives: [a.receipt_digest, a.patch_digest] })),
    ], out = new Set([`task:${task_id}`]), take = (x) => { for (const id of [x.id, ...x.gives]) if (id) out.add(nodeOf(id)); };
    all.filter((x) => x.own).forEach(take);
    // A receipt or a patch of the answer leads to it as well as its ID does.
    for (let grew = true; grew;) { grew = false; for (const x of all) if (!out.has(nodeOf(x.id)) && x.from.some((p) => p && out.has(nodeOf(p)))) { take(x); grew = true; } }
    return out;
  }

  return {
    recordAttempt(attempt) {
      checkAttempt(attempt, exclusion);
      const added = tried.append({ attempt, logged_at: new Date(clock()).toISOString() }, (entries) => {
        const old = entries.find((e) => e.attempt.id === attempt.id);
        if (old && digest(old.attempt) !== digest(attempt)) fail("refused", "attempt_changed", "attempts are append-only");
        return !old;
      });
      return added === null ? { status: "duplicate" } : { status: "recorded", trust: "unverified" };
    },
    /** Earlier tries with this symptom. They are leads, never evidence. */
    attempts({ fingerprint, as_of, replay = null }) {
      const time = utcMs(as_of), state = load();
      if (Number.isNaN(time)) fail("usage", "as_of_required");
      const answers = replay ? answerOf(state, replay) : new Set();
      return tried.entries().filter(({ attempt: a, logged_at }) => !answers.has(nodeOf(a.id)) && a.fingerprint === fingerprint && Math.max(utcMs(a.recorded_at), utcMs(logged_at)) <= time && state.live(nodeOf(a.id)) && !nowExcluded(a, exclusion)).map(({ attempt }) => ({ ...attempt, trust: "unverified" }));
    },

    admit({ experience, receipts, decision, at }) {
      const ok = admitExperience({ experience, receipts, decision, exclusion, authenticate, simulated, at }), state = load();
      // Asked again under the lock, because another process can add the same ID in the meantime.
      const isNew = (events) => {
        // A simulated entry could block or supersede a signed one, so one store never holds both.
        if (events.some((e) => e.type === "admit" && (e.authenticated === true) !== ok.authenticated)) fail("refused", "mixed_store", "simulated and signed entries need separate stores");
        const have = events.find((e) => e.type === "admit" && e.experience.id === experience.id);
        if (have && digest(have.experience) !== digest(experience)) fail("refused", "experience_changed", "a correction needs a new entry that supersedes the old one");
        return !have;
      };
      if (!isNew(proven.entries())) return { status: "duplicate" };
      if (experience.supersedes !== null && !state.entries.has(experience.supersedes)) fail("refused", "supersedes_unknown_entry");
      const tries = experience.body.failed_attempts ?? [], gone = new Set(impact.withdrawn());
      if (tries.some((a) => !state.attempted.has(a))) fail("refused", "unknown_attempt");
      if ([nodeOf(experience.id), ...inputsOf(ok)].some((p) => gone.has(p)) || tries.some((a) => !state.live(nodeOf(a)))) fail("refused", "input_withdrawn");
      const added = proven.append({ type: "admit", at, logged_at: new Date(clock()).toISOString(), revocation_sequence: state.now.sequence, ...ok }, isNew);
      load();
      return { status: added === null ? "duplicate" : "admitted" };
    },
    /** A merge was undone. The entry stays as history, because the reason is itself a lesson. */
    revert({ id, reverted_by, reason, at }) {
      const s = load();
      if (!s.entries.has(id) || !/^[0-9a-f]{40}$/.test(reverted_by) || !reason || Number.isNaN(utcMs(at))) fail("refused", "memory_malformed", "revert");
      proven.append({ type: "revert", id, reverted_by, reason, at, revocation_sequence: s.now.sequence });
    },
    /**
     * Withdraws one input by its ID: a record, a source, a receipt, a patch, a fixture, a commit (alone or as repo@sha),
     * "task:" and a task ID, a fingerprint, an attempt or a whole entry. Returns what became
     * unusable. known is false when nothing here uses the input yet. It is then kept for later entries.
     */
    withdraw({ input, reason, at }) {
      const s = load();
      if (typeof input !== "string" || !input || !reason || Number.isNaN(utcMs(at))) fail("refused", "memory_malformed", "withdrawal");
      const target = plain(input), own = [...s.entries.keys(), ...s.attempted].map(nodeOf);
      const known = own.includes(target) || impact.affected([target]).length > 0;
      proven.append({ type: "withdraw", input: target, reason, at, revocation_sequence: s.now.sequence });
      const { changed } = load();
      return { ...changed, known };
    },
    /** Every entry with its status and the revision that it comes from. history.mjs compares this with Git. */
    entries({ as_of }) {
      const time = utcMs(as_of), state = load(), statuses = statusesAt(state, time);
      if (Number.isNaN(time)) fail("usage", "as_of_required");
      return [...state.entries.values()].filter((e) => knownAt(e) <= time).map((e) => ({ id: e.experience.id, kind: e.experience.kind, repo: e.experience.repo, parents: e.experience.parents, supersedes: e.experience.supersedes, base: e.experience.body.pre_fix_sha ?? null, revision: e.experience.body.post_fix_sha ?? null, argv: e.experience.body.test?.argv ?? [], status: state.live(nodeOf(e.experience.id)) ? statuses.get(e.experience.id) : "withdrawn" })).sort((a, b) => compare(a.id, b.id));
    },
    /** Applies new revocations to everything derived and returns the memories and plans that changed. */
    refresh: () => load().changed,

    /**
     * hits are current experience. history holds superseded, reverted and expired entries, and those built on one of them, which must not be applied.
     * One symptom can have several causes. Then ambiguous is true, and the caller has to tell them apart.
     *
     * replay: { task_id, base_sha } asks as of the past. The entry that holds the answer to that task is left out.
     */
    lookup({ fingerprint, kind, as_of, repo, environment = null, replay = null }) {
      const time = utcMs(as_of);
      if (Number.isNaN(time)) fail("usage", "as_of_required");
      const all = load(), answers = replay ? answerOf(all, replay) : new Set(), state = { ...all, entries: new Map([...all.entries].filter(([id]) => !answers.has(nodeOf(id)))) }, hits = [], history = [];
      const statuses = statusesAt(state, time);
      let withheld = 0;
      for (const e of [...state.entries.values()].sort((a, b) => compare(a.experience.id, b.experience.id))) {
        const x = e.experience;
        if ((fingerprint !== undefined && x.body.fingerprint !== fingerprint) || (kind !== undefined && x.kind !== kind) || (repo !== undefined && x.repo !== repo)) continue;
        // Later knowledge is not mentioned, because even its existence is a hint.
        if (knownAt(e) > time || utcMs(x.valid_from) > time) continue;
        if (!state.live(nodeOf(x.id)) || nowExcluded(x, exclusion)) { withheld++; continue; }
        const status = statuses.get(x.id), note = state.notes.find((n) => n.type === "revert" && n.id === x.id && utcMs(n.at) <= time);
        const out = { id: x.id, node: nodeOf(x.id), kind: x.kind, status, trust: e.authenticated === true ? "reviewed" : "simulated", authenticated: e.authenticated === true, admitted_at: e.at, scope: x.scope, counterevidence: x.counterevidence, body: x.body, receipt_digests: e.receipt_digests, decision_digest: e.decision_digest, environment_matches: environment === null || x.kind !== "repair" ? null : digest(environment) === digest(x.body.environment), ...(note ? { reverted: { by: note.reverted_by, reason: note.reason } } : {}) };
        (status === "current" ? hits : history).push(out);
      }
      const causes = new Set(hits.filter((h) => h.kind === "repair").map((h) => h.body.cause.id));
      return { hits, history, withheld, ambiguous: causes.size > 1, revocation_sequence: state.now.sequence };
    },
  };
}
/** The revocation state of a release store, in the form that openMemory() reads. */
export const revocationsOf = (store) => () => ({ sequence: store.status().notice?.sequence, withdrawn: store.revoked() });
