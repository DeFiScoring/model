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

A decision or a review finding needs a citation and human approval. For authenticated admissions, a separate independent passing receipt must cover the exact decision packet or reviewed patch. The receipt binds the repository and, when there is a citation to that repository, the cited revision. Its verifier cannot admit the entry. If it cites a document, `parents` must name the released record so a withdrawal can invalidate the entry.

## From an accepted patch

`accepted_change()` reads the facts that Git can prove: both commits, the changed paths and that the commit is on the accepted branch. `draft_from_accepted()` adds a diagnosis, the failure and three receipts, and returns a draft. When something is missing, it returns `insufficient` with the list. It never reads a commit message or a pull request text for the cause, so a merge alone teaches nothing. The draft still needs `admit()`.

`sync_history()` compares the entries with the accepted branch:

- A commit named by "This reverts commit" ends the entry that came from it. It is enough when one commit of the change, or the merge that brought it in, was reverted. A second revert does not bring the entry back. Prove the change again from the commit that reapplied it.
- An entry that builds on a reverted or replaced one gets the status `parent_changed` and is no longer returned as current.
- `accepted_change()` refuses a change that was already reverted.
- A revert without a commit ID, an unknown commit and a removed regression test are reported for a person.
- Without `since`, the whole branch is read. Do that after an entry was admitted, because its commit can already be reverted.

## Interface for Session 01

`open_access(memory)` in `access.py` returns `dsi.memory-access.v1`. It cannot write. Within v1, fields are only added.

- `advice(repo=, as_of=, paths=, fingerprint=, kind=, environment=, replay=)` returns current entries that an authenticated person approved. `status` is `ok`, `ambiguous` or `none`, and `none` means that nothing is proven.
- `not_advice` holds the rest and the reason: ended entries with their status and cause but without the repair, entries that nobody authenticated, entries for another environment, and counts.
- `check_plan(plan_id=, memory_ids=, as_of=)` says `stale` as soon as one entry was reverted, replaced, withdrawn, expired, is unknown, was approved by nobody that was authenticated, or may not be shown any more. A plan has to keep the IDs that it was built on. Check it again right before the work starts.
- `lookup()` filters entries without current standing before returning them to the planner. The private store's raw lookup can still show unbound historical entries for audit.

## Reading

- `hits` are current. `history` holds superseded, reverted and expired entries. Do not apply those.
- One symptom can have several causes. Then `ambiguous` is true, and every cause is returned.
- Entries that were added after the question's date are not mentioned. A replay also leaves out the entry that solved the task, and everything that replaced it or was derived from it.
- An attempt counts from the day it was written down. A date that its author states cannot place it earlier.
- Current exclusions also apply to entries that are already stored.
- Revocations are read again on every call. Revoking an input hides every entry derived from it and reports the plans that became stale.
- `replay.py` compares diagnoses with and without memory. It sends only the task identity, time, repository, base and fingerprint. If the returned memory contains an answer digest or the answer's commit, the replay marks the case invalid and withholds that memory from the diagnoser.
- Each replay read uses one verified attempt-log snapshot for both the exclusion check and the result.

## Commands

This package has no command of its own. `dsi-intelligence research maintain` reads it, applies reverts and checks pending plans.

## Storage

Each store is an append-only log in which every entry contains the digest of the one before it. Its length is also written to a watermark file outside the store, so a restored backup is refused. After a deliberate restore, a person has to repair the watermark. The lock ends with the process that holds it.

IDs start with `exp.` for an entry and with `attempt.` for an attempt, so neither can take the name of a record.

Blind prompts, expected answers, reviewer notes, transcripts and credentials are refused.

## Rollback example

Nothing is deleted. A wrong entry is ended, and everything built on it ends with it:

```python
memory.revert(id="exp.limiter", reverted_by=commit, reason="The fix was undone.", at=at)
memory.withdraw(input="exp.limiter", reason="The evidence was wrong.", at=at)
```

`revert` keeps the entry as history. `withdraw` hides it. Do not restore an old copy of the store: the watermark refuses it.

The measured revision, commands and counts are in [ACCEPTANCE.md](../../../../intake/catalog/ACCEPTANCE.md).

## Limitations

- A wrong link in `parents` is not found. The store cannot check that the record in `parents` is the one that is cited.
- Past work that is written down today is not visible to a replay of an earlier date, unless it is an approved entry with that approval date.
- Admission trusts the contents of a receipt. Producing and signing receipts belongs to #17 and #18, which are not available yet.
- The secret and evaluation filters recognise known names and formats only.
- `dsi-intelligence research maintain` runs `sync_history()`, but no schedule is installed. A revert that Git does not mark, such as a manual edit, is not found.
- In the synthetic authority replay, one independently verified repair changed a later diagnosis from abstention to correct. The same task and cutoff returned to abstention after the authority withdrew the decision. These fixtures measure the behavior of the replay and its standing checks.
- The watermark protects against an old copy. It does not protect against someone who can write to both places.

- Every call reads and checks the whole log again. The time of a call grows with the number of entries, and that of filling a store with its square.

## Stores of the JavaScript version

Both versions read and write the same files, and either can go on where the other stopped. The tests compare answers and stored bytes on generated operations. One thing differs:

- An ID or digest that is not text, such as `null` or `["x"]`, is refused with `memory_malformed`. The JavaScript version turned it into text first.

## Withdrawing and dates

- `withdraw(input=...)` takes the ID of a record, source, receipt, patch, fixture, commit (alone or as `repo@sha`), task (`task:` and its ID), fingerprint, attempt or entry. It ends everything that rests on it. A later admission that rests on it is refused.
- An entry counts from the day it was written down, or from its admission date when that is later. A question about an earlier day does not show it.
- Who wrote the patch can verify neither the patch nor the fixture.

## Who decided

A decision names a person but proves nothing. Pass `authenticate(envelope, {"purpose": ..., "subject": ..., "at": ...})` to `open_memory()`. It checks the proof and returns the decision, or raises. The purpose is `experience_admit`. Without it, the store can be read and admits nothing. Tests pass `simulated=True`. One store holds either simulated or signed entries, and the other kind is refused with `mixed_store`. That also holds after a withdrawal. If a simulated entry got into a real store, start a new one in new directories with a new watermark, and admit the signed entries again. Such an entry has the trust `simulated`, and `advice()` leaves it out.

`MemoryAdmission` records the private authority request and completed attempt number next to the exact decision digest. Readers can use `open_memory(standing=service.reference_standing, ...)`, where `service` is the same installed authority. Each advice or plan read checks current standing. The same reference is checked once per read, and a later attempt for the same request cannot establish standing for an earlier effect. The reference stays in the journal and is absent from advice and plan reports.

A confirmed withdrawal withholds the entry and derived advice. An unavailable authority withholds guidance until standing can be checked again. Older entries without a reference remain in private audit history. Re-establish trust with a fresh independent review and a new entry superseding the old one. A restored journal still needs a current authority and an intact external watermark.

`dsi-engineering engineer prepare` uses the operator's `DSI_AUTHORITY_HOST` when memory is configured. The Python service only reads outcome and standing. The prepared dossier can name the earlier repair and its cause ID. The private authority request, raw journal, patch and diagnosis text stay in their stores. An expired or withdrawn decision removes the entry from a new preparation even when the release notice still allows its source.

Run `uv run --locked python tests/research/measure_standing.py 100` and repeat at 1,000 decisions. The default uses the test stand-in to measure the Python path. Supply `--installed` with `DSI_AUTHORITY_BIN` set to the installed test authority to include its process and ledger costs. The workload and approval keys are synthetic.
