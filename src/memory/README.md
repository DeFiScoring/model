# Engineering memory (#27)

Keeps what was tried and what was proven, in two separate stores.

| | Attempts | Verified experience |
|---|---|---|
| Who writes | Anyone, including a model | Only through `admit()` |
| Content | Hypothesis, outcome and reason | Repair, decision or review finding |
| Trust | Always `unverified` | Reproduced and approved by a person |
| Read with | `attempts()` | `lookup()` |

## Admission of a repair

1. The test fails on the commit before the fix.
2. The patch passes on the same commit, run by an independent verifier that is not a model.
3. The regression fixture passes, with its negative example.
4. A person who is neither the proposer nor the author of a receipt approves the exact entry and its receipts.

A decision or a review finding needs a citation and the same approval. If it cites a document, `parents` must name the released record, because only a record can be revoked.

## From an accepted patch

`acceptedChange()` reads the facts that Git can prove: both commits, the changed paths and that the commit is on the accepted branch. `draftFromAccepted()` adds a diagnosis, the failure and three receipts, and returns a draft. When something is missing, it returns `insufficient` with the list. It never reads a commit message or a pull request text for the cause, so a merge alone teaches nothing. The draft still needs `admit()`.

`syncHistory()` compares the entries with the accepted branch:

- A commit named by "This reverts commit" ends the entry that came from it. It is enough when one commit of the change, or the merge that brought it in, was reverted. A second revert does not bring the entry back. Prove the change again from the commit that reapplied it.
- An entry that builds on a reverted or replaced one gets the status `parent_changed` and is no longer returned as current.
- `acceptedChange()` refuses a change that was already reverted.
- A revert without a commit ID, an unknown commit and a removed regression test are reported for a person.
- Without `since`, the whole branch is read. Do that after an entry was admitted, because its commit can already be reverted.

## Interface for Session 01

`openAccess(memory)` in `access.mjs` returns `dsi.memory-access.v1`. It cannot write. Within v1, fields are only added.

- `advice({ repo, as_of, paths, fingerprint, kind, environment, replay })` returns current entries that an authenticated person approved. `status` is `ok`, `ambiguous` or `none`, and `none` means that nothing is proven.
- `not_advice` holds the rest and the reason: ended entries with their status and cause but without the repair, entries that nobody authenticated, entries for another environment, and counts.
- `checkPlan({ plan_id, memory_ids, as_of })` says `stale` as soon as one entry was reverted, replaced, withdrawn, expired, is unknown, was approved by nobody that was authenticated, or may not be shown any more. A plan has to keep the IDs that it was built on. Check it again right before the work starts.
- `lookup()` is the call below, so `priorExperience()` in `src/planning` takes the object as it is.

## Reading

- `hits` are current. `history` holds superseded, reverted and expired entries. Do not apply those.
- One symptom can have several causes. Then `ambiguous` is true, and every cause is returned.
- Entries that were added after the question's date are not mentioned. A replay also leaves out the entry that solved the task, and everything that replaced it or was derived from it.
- An attempt counts from the day it was written down. A date that its author states cannot place it earlier.
- Current exclusions also apply to entries that are already stored.
- Revocations are read again on every call. Revoking an input hides every entry derived from it and reports the plans that became stale.
- `replay.mjs` compares diagnoses with and without memory. One visible answer makes the whole run invalid.

## Storage

Each store is an append-only log in which every entry contains the digest of the one before it. Its length is also written to a watermark file outside the store, so a restored backup is refused. After a deliberate restore, a person has to repair the watermark. The lock ends with the process that holds it.

IDs start with `exp.` for an entry and with `attempt.` for an attempt, so neither can take the name of a record.

Blind prompts, expected answers, reviewer notes, transcripts and credentials are refused.

## Rollback example

Nothing is deleted. A wrong entry is ended, and everything built on it ends with it:

```js
memory.revert({ id: "exp.limiter", reverted_by: commit, reason: "The fix was undone.", at });
memory.withdraw({ input: "exp.limiter", reason: "The evidence was wrong.", at });
```

`revert` keeps the entry as history. `withdraw` hides it. Do not restore an old copy of the store: the watermark refuses it.

The measured revision, commands and counts are in [ACCEPTANCE.md](../../intake/catalog/ACCEPTANCE.md).

## Limitations

- A wrong link in `parents` is not found. The store cannot check that the record in `parents` is the one that is cited.
- Past work that is written down today is not visible to a replay of an earlier date, unless it is an approved entry with that approval date.
- Admission trusts the contents of a receipt. Producing and signing receipts belongs to #17 and #18, which are not available yet.
- The secret and evaluation filters recognise known names and formats only.
- `dsi research maintain` runs `syncHistory()`, but no schedule is installed. A revert that Git does not mark, such as a manual edit, is not found.
- The replay has run on synthetic tasks only. It shows that the measurement works, and not that memory helps.
- The watermark protects against an old copy. It does not protect against someone who can write to both places.

## Withdrawing and dates

- `withdraw({ input })` takes the ID of a record, source, receipt, patch, fixture, commit (alone or as `repo@sha`), task (`task:` and its ID), fingerprint, attempt or entry. It ends everything that rests on it. A later admission that rests on it is refused.
- An entry counts from the day it was written down, or from its admission date when that is later. A question about an earlier day does not show it.
- Who wrote the patch can verify neither the patch nor the fixture.

## Who decided

A decision names a person but proves nothing. Pass `authenticate(envelope, { purpose, subject, at })` to `openMemory()`. It checks the proof and returns the decision, or throws. The purpose is `experience_admit`. Without it, the store can be read and admits nothing. Tests pass `simulated: true`. One store holds either simulated or signed entries, and the other kind is refused with `mixed_store`. That also holds after a withdrawal. If a simulated entry got into a real store, start a new one in new directories with a new watermark, and admit the signed entries again. Such an entry has the trust `simulated`, and `advice()` leaves it out.

The port does not make a decision single-use and does not notice a reviewer who is withdrawn later. The authority ledger ([#47](https://github.com/DeFiScoring/model/issues/47)) does the first. Withdraw what the reviewer admitted for the second.
