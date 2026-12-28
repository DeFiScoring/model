# Trust map: what each approval relies on

State of `main` at `046a76a` on 26 December 2026.

[`src/authority/decisions.v1.json`](../../src/authority/decisions.v1.json) lists every place that acts on a decision. A test searches the source for them and fails on one that is not listed.

## Which decisions need an identity

| Decision | Needs | Operation |
|---|---|---|
| Submit a pull request | A person's signature | `pr_submit` |
| Grant rights to a source | A person's signature | `rights_grant` |
| Admit knowledge, admit an experience | A person's signature | `knowledge_admit`, `experience_admit` |
| Close a research gap | A person's signature | `gap_close` |
| Review a patch or evidence | A signature of a registered reviewer | `task_review` |
| Abstain from a review | The same. It never counts as a review | `review_abstain` |
| Settle a task, adopt a restored task store | A person's signature | `task_resolve`, `store_adopt` |
| Send something to a hosted model | A person's signature. Stub only | `hosted_send` |
| Recommend a release | A person's signature | `release_decide` |
| Restart, roll back or close a workflow | A person's signature, one operation each | `workflow_restart`, `workflow_rollback`, `workflow_close` |
| Restart the whole lifecycle, adopt its restored ledger | A person's signature, one operation each | `lifecycle_restart`, `lifecycle_adopt` |
| Each step on GitHub: branch, commit, draft, reviewers, comment, new check run, draft release and undoing them | A person's signature for each step. Rust only | `create_branch`, `push_commit`, `create_draft_pull`, `request_reviewers`, `create_comment`, `rerun_checks`, `create_draft_release`, `delete_draft_release`, `close_pull`, `delete_branch` |
| State how an interrupted operation ended | A signature of a person who did not run it, for one attempt | `operation_resolve` |
| Restart after a stop, confirm the time | A person's signature, one each | `authority_resume`, `clock_reset` |
| Change who is trusted | A person's signature under the old policy | `trust_policy_update` |
| **Stop, withdraw a right** | **Nothing.** Taking rights away must never wait | – |
| Import an upstream file | The reviewed file in Git | – |
| Qualify a model or skill | A check that nobody has yet. Test identities must never lead to "qualified" | – |

The policy in force names the reviewers and purposes for each operation. An operation that it does not name is refused, so none of these is enabled by default.

Without an identity, a decision may only appear in tests and in the simulated lifecycle, whose results say so.

## Why separate operations

Before, `task_resolve` stood for release, rollback, restart, close and adoption. A digest kept them apart, so one could not be used for another. Two things were still missing. The person signed a name that did not say what would happen. And the policy could not give rollback and release to different people. A test now tries a signature for each operation against all others.

## Today on `main`

| Service | Adapter | A direct call with a decision that the caller wrote |
|---|---|---|
| Broker | `ledger.brokerApprovals()` | Refused |
| Submission | `submitBundle` | Refused by the broker |
| Task store | `createScheduler` | Refused if the adapter opened the store. Otherwise reviews are accepted and marked. Settling and adopting are refused |
| Knowledge | `createAdmission` | Accepted and marked. Such a record fits only into a synthetic release. For any other, `buildProvenRelease()` asks the ledger, which also notices a reviewer who was withdrawn later and a stop |
| Memory | `createAdmission` | Refused if the store uses the adapter's `authenticate`. Otherwise accepted and marked |
| Research gap | `createResearch` | Refused, unless the call says that it is a simulation |
| Hosted stub | `createHostedGate` | Reaches no transport if the adapter opened it. Otherwise it reaches the stub |
| Rights grant | `createRights` | `createAdmission({ ready })` refuses an unsigned or withdrawn grant. Without it: accepted |
| Lifecycle | `AuthorityPort` of #51 | Refused. The mock authority accepts keys that anybody can derive, and says so |
| Qualification | None, on purpose | Stays pending |
| `dsi ask` | None | A fixed local rule, signed by nobody. It says `kind: tool` |

`createAdmission`, `createResearch` and `createScheduler` do not record anything as done if the service never asked who decided. The hosted stub has no such check, so its gate lets data through only during an accepted call.

Who opens a broker session is still **named by the caller** (threat D13). No code authenticates actors.

## Requests to other owners

1. **#8:** `admit()` should refuse without `authenticate`, unless the call says that it is a simulation. Done: the record says which it was, and the release gate asks `ledger.standing(request)`.
2. **#27:** the same default for the memory store. Done for the research queue (#30).
3. **#28, #29:** an `authenticate` option for `createHosted().send()`.
4. **#51:** use the operations above instead of `task_resolve`. `halted()` should also ask `authority.stopping()`: until a stop is durable, the lifecycle still grants its simulated effects. `verify()` should read everything in one `authority.read()`.
5. **#17:** the application passes unsigned reviews. That fits its synthetic work only. Anything else needs `createScheduler`.
6. **#13, #4:** compare registered identities instead of names.
7. **Whoever builds the host:** authenticate the actor before `openSession`.
