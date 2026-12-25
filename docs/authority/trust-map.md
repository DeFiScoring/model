# Trust map: what each approval relies on

State of `main` at `194aad0` on 25 December 2026, plus the changes of #47 in the pull request that updates this file. "Unsigned" means that any caller can write the decision.

| Operation | Code | Who says who decided | Reuse | Withdrawal | State |
|---|---|---|---|---|---|
| Broker request, restart | `policy/capabilities` | Signature | Once, durable | Read on every call | Durable, with anchor |
| Open a broker session | the same | **The caller names the actor** | – | Read on every call | Durable |
| Signed release, notice | `src/knowledge/release` | Signature by a release key | By generation | By notice | Durable, with watermark |
| Admit knowledge | `record.mjs` `admit` | By the `authenticate` option. Without it **unsigned, and the record does not say so** | **Until it expires** | None for the reviewer | Caller stores it |
| Rights grant for a source | `record.mjs` `checkGrant` | **Unsigned names** | Reusable by design | By notice | Inside the record |
| Admit experience | `src/memory/admission.mjs` | By `authenticate`. Without it unsigned and marked so | One entry per ID | By impact map | Durable |
| Close a research gap | `src/research/queue.mjs` | By `authenticate`. Without it unsigned and marked so. Kind must be `human` | One close per gap | None | Durable |
| Review a task, resolve, adopt | `src/orchestration/store.mjs` | By `authenticate`. Without it reviews are unsigned and marked so, and adoption is refused | One review of each kind | None after acceptance | Durable, with anchor |
| Task leases | the same | The caller names the writer. The fencing token decides | One writer | By a later lease | Durable |
| Verification receipt, submission | `src/review` | Signature | Once, through the broker | Through the broker | Durable |
| Hosted transfer, stub | `src/routing/hosted.mjs` | **Unsigned** | **Once per process, in memory** | None | **Memory only** |
| Model call | `src/inference/grants.mjs` | Broker, or a plain local policy decision | Per grant | Polled while running | Durable in the broker |
| `dsi ask` | `src/assistant/backend.mjs` | Local policy, signed by nobody. It says `kind: tool` | Per request | None | None |
| Simulated release, rollback, close, resume, adopt | `src/operations/ledger.mjs` | `MockAuthority`: real signatures by keys that anybody can derive | Once, by decision ID | Read on every call | Durable, with its own anchor |
| Reviews in the simulated lifecycle | `src/operations/reviews.mjs` | The same mock | Per patch | Read on every call | Durable |
| Import an upstream file | `src/compat/gate.mjs` | **Unsigned**, but in a reviewed file in Git | Reusable by design | By a commit | Git |
| Accept a qualification | `evaluation/protocol/gates.mjs` | By the `verifyDecision` option. Without it the result stays pending | Reusable for the same assessment | None | Report only |
| Reviews of a repair | `src/engineering/repair.mjs` | By the `sign` option. Without it unsigned | – | – | The task store keeps them |
| Evaluation runs | `evaluation/runner` | **Names in configuration** | – | – | Report only |

## Adapters of #47

All of them bind issuer, reviewer, purpose, audience, task, repository, revision, input digest, expiry, decision ID and both epochs. All of them accept test identities only.

| Service | Adapter | A direct call without the ledger |
|---|---|---|
| Broker | `ledger.brokerApprovals()` | Refused |
| Submission | `submitBundle` | The broker refuses it |
| Scheduler | `createScheduler` | Refused |
| Knowledge, memory | `createAdmission` | **Still possible** |
| Rights grant | `createRights`. The reviewer whom the grant names signs it. `createAdmission({ ready })` then refuses an unsigned or withdrawn grant | **Still possible** |
| Research gap | `createResearch` | Refused by the queue that the adapter opened |
| Simulated lifecycle | None here. The branch `claude/dsi-51-authority-port` of #51 has its own, `AuthorityPort` | Not on `main` yet |
| Hosted stub | `createHostedGate` | **Still possible**, with a stub transport only |
| Qualification | None, on purpose. Test identities must never lead to "qualified" | Stays pending |

## Requests to other owners

1. **#8:** store whether the admission was authenticated, as the memory and research stores do. Today a record that nobody signed looks like one that somebody did.
2. **#8, #27, #30:** refuse to start a real store without `authenticate`. The option exists; the default is still open.
3. **#8:** `exported_by`, `granted_by` and `reviewer` are free text. A host has to pass `principal`, and `createRights` needs the same mapping.
4. **#28, #29:** an `authenticate` option for `createHosted().send()`. The consent record in memory can then go.
5. **#17:** `repair()` calls `store.review()` directly. A store that `createScheduler` opened refuses that, which is safe but means that the two do not work together yet. `repair()` should take the adapter's `review` instead.
6. **#51:** `AuthorityPort` uses `task_resolve` for every decision about the lifecycle. The operations `release_decide` and `workflow_resolve` with the audience `operations` now exist for that. `halted()` should also ask `authority.stopping()`, so that effects end before the halt has its lock. An abstention still has no place in a review.
7. **Whoever builds the host:** authenticate the actor before `openSession`. No code does that today (threat D13).
