# Merge plan

Issue: #48. This is a proposal for the person who merges. It authorizes nothing. Exact commits are in the sealed report that is attached to the pull request, not here, because they move.

## Order

**All pull requests in this table are merged.** It stays as a record of the first stack.

A rehearsal checks the complete stack at its exact commits. It checks no shorter prefix of a list like this. To check the first few steps alone, use `--only`, and note that such a subset never counts as a pass.

For the pull requests that are open now, make a new manifest. It lists them with their commits, which of them contain others, and which of them change the same files. Three rules then give the order:

1. A pull request that contains another one comes after it.
2. The website lock and other shared files (#2) go in before their users.
3. After each merge, make a new manifest and rehearse the rest.

| Step | Pull request | Issue | Why here |
|---|---|---|---|
| 1 | 34 Foundation | #2 | Everything is stacked on it |
| 2 | 45 Node minimum | #2 | The locked packages of 34 need 22.18, so its own declared minimum is wrong until this is in |
| 3 | 54 Owners for #46 to #51 | #2 | 40 and 44 already contain it |
| 4 | 55 Website lock | #2 | Clears the stale lock before anyone builds on it |
| 5 | 43 Service roles and stores | #2 | Changes the shared contract, so it goes in before its users |
| 6 | 35 Tree-sitter dependency | #2 | The only new runtime dependency |
| 7 | 36 Code index | #9 | Needs 35 |
| 8 | 38 GitHub evidence | #15 | Independent |
| 9 | 57 Planning engine | #49 | Needs 38 |
| 10 | 40 Broker, runner, review and authority | #3, #14, #18, #31, #47 | Largest security surface. Review it alone |
| 11 | 53 Isolation job | #2, #14 | Needs 40. From here the jail tests run in CI |
| 12 | 44 Intake, releases, retrieval, dossiers, memory and anomalies | #5, #7, #8, #12, #19, #27, #30, #50 | Needs nothing unmerged at this point |
| 13 | 37 Local inference, assistant and routing | #6, #10, #11, #13, #29, #32 | Joins the broker of 40 and the retrieval of 44 |
| 14 | 52 Assurance, chains, replay, lending and risk | #20 to #24 | Independent |
| 15 | 42 Evaluation and validation | #4, #25, #26, #28, #33 | Reads the roles that 43 changes |
| 16 | 39 Orchestration | #16 | Needs 36 |
| 17 | 41 Engineering repair | #17 | Needs 39 |
| 18 | 56 Stack rehearsal | #48 | From here the scenarios run in every pull request, because all parts are present |

An issue that is not listed as delivered here is not claimed. Check it against its own pull request.

## How to merge a stacked pull request

1. Use a merge commit. A squash gives the base new commit IDs, and every pull request above it then shows conflicts in files that nobody changed twice.
2. After a base is merged, change the base of its children to `main`. GitHub does this by itself only when the merged branch is deleted.
3. Wait for a new CI run on the child. The earlier run was against another base.
4. After 40 and 53, make `Isolation` a required check. A person with admin rights has to do that.
5. Make a new manifest after each merge. The old report is invalid from that moment, and `verify` says so.

## What still blocks use

The first group blocks merging. The second does not, but a path stays unusable until it is solved. `rehearse` prints the current state of the second group.

| Blocker | Issue | Who can clear it |
|---|---|---|
| No pull request has a human review | #1 | A person, for each pull request |
| An independent person has not repeated the rehearsal | #48 | A person who did not write it |
| No role may send restricted research to a local model | #3 | A person decides. Refusal is the safe state and can stay |
| `dsi ask` takes no research release | #13, #12 | Owner of #13. The adapter exists |
| `dsi ask` uses its own fixed policy and no broker session | #13, #3 | Owner of #13 |
| The service roles are defined and not used yet | #3, #18 | Owner of #3 and #18. It changes who signs, so it needs review |
| Results without a score cannot be validated in `src/validation` | #25, #24 | Owner of #25 adopts, changes or rejects the proposal in `calculation.mjs` |
| Real draft pull requests are switched off | #18, #3 | The programme owner. Leave it off until #3 is accepted |
| The capability policy and its limits are marked provisional | #3 | The programme owner |
| The website has no licence file, so every import stays refused | #2 | The website owner |

## Migration

Nothing has been released, so no stored data has to be converted.

- Private stores live under `DSI_HOME`. 43 adds the stores `authority` and `runner` and changes none of the others. Data that a branch made while it was under review has no migration path, so start with an empty `DSI_HOME`.
- Update Node to 22.18 or later before step 2, then run `npm ci`.
- The website lock moves in step 4. Fixtures in other areas keep their own older pins on purpose.

## Rollback

Revert the merge commit with `git revert -m 1`, newest first. Never rewrite `main`.

| To take out | First take out | What is left behind |
|---|---|---|
| 56 | nothing | nothing |
| 41 | 56 | nothing |
| 39 | 56, 41 | task databases under `DSI_HOME/tasks` |
| 42, 52 | 56 | nothing |
| 37 | 56 | usage ledgers under `DSI_HOME` |
| 44 | 56 | knowledge stores under `DSI_HOME`. Publish a revocation notice first if a release was used |
| 53 | nothing. The jail tests then no longer run in CI | nothing |
| 40 | 56, 53 | authority and anchor files. Halt the authority first |
| 57 | 56 | nothing |
| 38 | 56, 57 | nothing |
| 36 | 56, 41, 39 | nothing |
| 35 | 56, 41, 39, 36 | nothing |
| 43 | the users of the service roles, if any exist by then | nothing |
| 55, 54, 45 | nothing. 54 makes files of #46 to #51 fail the ownership check | nothing |

After a rollback, run `npm ci`, `npm run check` and a new rehearsal.
