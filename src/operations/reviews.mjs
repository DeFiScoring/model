// Chooses reviewers and judges the reviews that came back. A review counts only for the exact patch and head,
// from a registered reviewer who is not the author, while it is valid, and only until something changes.
import { compare, digest } from "../lib/canonical.mjs";
import { utcMillis } from "../contracts/index.mjs";

const STRICT = { deny: 2, abstain: 1, allow: 0 };

export const REQUIRED_ROLES = Object.freeze(["independent-code-reviewer", "security-reviewer"]);
/** One spelling for an ID or a person: no letter case, no width, no spaces and nothing invisible. */
export const plain = (s) => String(s).normalize("NFKC").replace(/[\p{Cf}\p{Zs}\s]/gu, "").toLowerCase();
export const same = (a, b) => plain(a) === plain(b);

/**
 * registry: [{ id, person, role, kind, expertise: [path prefix], load }]. `person` joins the accounts of one person or model.
 * Returns { reviewers, missing }. The choice depends only on its input.
 */
export function selectReviewers({ registry, author, paths, excluded = [], keep = [], isRevoked = () => false }) {
  const score = (r) => paths.filter((p) => r.expertise.some((e) => p.startsWith(e))).length;
  const free = (r) => r.role !== "human-owner" && !same(r.id, author.id) && !same(r.person, author.person) && !excluded.some((x) => same(x, r.person)) && !isRevoked(r.id);
  const chosen = [];
  const missing = [];
  for (const role of REQUIRED_ROLES) {
    const pool = registry.filter((r) => r.role === role && free(r) && score(r) > 0 && !chosen.some((c) => same(c.person, r.person)));
    const kept = pool.find((r) => keep.includes(r.id));
    const best = kept ?? pool.sort((a, b) => score(b) - score(a) || (a.load ?? 0) - (b.load ?? 0) || compare(a.id, b.id))[0];
    if (best) chosen.push({ id: best.id, person: best.person, role }); else missing.push(role);
  }
  return { reviewers: chosen, missing };
}

/**
 * envelopes: signed decisions as they came in. threads: [{ id, resolved }] of the pull request.
 * An objection does not end by waiting: it holds until its author signs something newer or the patch changes, also when
 * its time is over or a restored ledger started a new generation. An approval ends in both cases.
 * status: approved | changes_requested | rejected | pending
 */
export function judge({ view, envelopes, threads, authority, epoch, now }) {
  // The patch digest covers repository, base, paths, modes and bytes, as in #40. A changed candidate has another one.
  const subject = view.patch_digest;
  const refused = [];
  const latest = new Map();
  for (const e of envelopes) {
    const ask = (at, gen, historic = false) => authority.verify(e, { kind: "review", subject_kind: "patch", subject, exclude: { id: view.author.id, person: view.author_person }, epoch: gen, now: at, about: { task_id: view.task.id, issue: view.issue, repo: view.repo, revision: view.base_sha }, historic });
    const code = ask(now, epoch);
    // First which decision of a reviewer is the newest, and only then whether it still holds. Otherwise an approval that
    // ran out would bring back the objection that it had replaced.
    const over = ["expired", "from_an_earlier_epoch"].includes(code) && e.epoch <= epoch && utcMillis(e.decision.decided_at) <= now && ask(utcMillis(e.decision.decided_at), e.epoch, true) === null;
    const by = e?.decision?.decided_by?.id ?? null;
    if (code && !(over && e.decision.outcome === "deny")) refused.push({ by: typeof by === "string" ? by.slice(0, 128) : null, code });
    if (code && !over) continue;
    const d = e.decision; const old = latest.get(d.decided_by.id)?.d; const newer = old ? utcMillis(d.decided_at) - utcMillis(old.decided_at) : 1;
    // A later review replaces an earlier one. At the same moment the stricter one counts.
    if (newer > 0 || (newer === 0 && STRICT[d.outcome] > STRICT[old.outcome])) latest.set(d.decided_by.id, { d, holds: code === null || d.outcome === "deny" });
  }
  const all = [...latest.values()].filter((x) => x.holds).map((x) => x.d).sort((a, b) => compare(a.decided_by.id, b.decided_by.id));
  const open = threads.filter((t) => !t.resolved).map((t) => t.id).sort(compare);
  const accepted = [];
  const waiting = [];
  for (const r of view.reviewers) {
    const d = all.find((x) => x.decided_by.id === r.id);
    if (d?.outcome === "allow" && d.decided_by.role === r.role) accepted.push({ by: r.id, role: r.role, decision: d.id, digest: digest(d), expires_at: d.expires_at }); else waiting.push({ by: r.id, role: r.role, abstained: d?.outcome === "abstain" });
  }
  // An objection by any valid reviewer counts, also when somebody else was assigned.
  const deny = all.filter((d) => d.outcome === "deny");
  const covered = REQUIRED_ROLES.every((role) => accepted.some((a) => a.role === role));
  const status = deny.some((d) => d.reason !== "changes_requested") ? "rejected" : deny.length ? "changes_requested" : covered && !waiting.length && !open.length ? "approved" : "pending";
  return { status, head: view.head, patch_digest: view.patch_digest, accepted, waiting, objections: deny.map((d) => ({ by: d.decided_by.id, reason: d.reason, digest: digest(d) })), open_threads: open, refused: refused.sort((a, b) => compare(`${a.by} ${a.code}`, `${b.by} ${b.code}`)) };
}
