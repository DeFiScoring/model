# Trust map: what each approval relies on

State of the open pull requests on 24 December 2026, read for #47. "Unsigned" means that any caller can write the decision.

| Operation | Code | Who says who decided | Reuse | Withdrawal | State |
|---|---|---|---|---|---|
| Broker request, restart | `policy/capabilities` (40) | Signature | Once, durable | Read on every call | Durable, with anchor |
| Open a broker session | the same | **The caller names the actor** | – | Read on every call | Durable |
| Signed release, notice | `src/knowledge/release` (44) | Signature by a release key | By generation | By notice | Durable, with watermark |
| Admit knowledge | `record.mjs` `admit` (44) | **Unsigned** | **Until it expires** | **None for the reviewer** | Caller stores it |
| Rights grant for a source | `record.mjs` `checkGrant` (44) | **Unsigned names** | Reusable by design | By notice | Inside the record |
| Admit experience | `src/memory/admission.mjs` (44) | **Unsigned** | One entry per ID | By impact map | Durable |
| Close a research gap | `src/research/queue.mjs` (44) | **Unsigned**, kind must be `human` | One close per gap | None | Durable |
| Review a task, resolve, adopt | `src/orchestration/store.mjs` (39) | By the `authenticate` option. Without it, reviews are **unsigned** and marked so | One review of each kind | None after acceptance | Durable, with anchor |
| Verification receipt, submission | `src/review` (40) | Signature | Once, through the broker | Through the broker | Durable |
| Hosted transfer, stub | `src/routing/hosted.mjs` (37) | **Unsigned** | **Once per process, in memory** | None | **Memory only** |
| Model call | `src/inference/grants.mjs` (37) | Broker | Per grant | Polled while running | Durable in the broker |
| Import an upstream file | `src/compat/gate.mjs` (34) | **Unsigned**, but in a reviewed file in Git | Reusable by design | By a commit | Git |
| Accept a qualification | `evaluation/protocol/gates.mjs` (42) | By the `verifyDecision` option. Without it, the result stays pending | Reusable for the same assessment | None | Report only |
| Reviews and receipt of a patch | `src/engineering/review.mjs` (41) | **Unsigned.** The caller names the reviewer | – | – | The task store keeps them |
| Evaluation runs | `evaluation/runner` (42) | **Names in configuration** | – | – | Report only |

## What #47 changes

| Service | Adapter | A direct call without the ledger |
|---|---|---|
| Broker | `ledger.brokerApprovals()` | Refused |
| Submission | `submitBundle` | The broker refuses it |
| Scheduler | `createScheduler` | Refused |
| Knowledge, memory | `createAdmission` | **Still possible** |
| Hosted stub | `createHostedGate` | **Still possible**, with a stub transport only |
| Qualification | None, on purpose. Test identities must never lead to "qualified" | Stays pending |

## Requests to other owners

1. **#8, #27:** let only the adapter call `admit()`, or accept an `authenticate` function as the task store does.
2. **#28 and the hosted stub:** the same for `createHosted().send()`. The consent record in memory can then go.
3. **#8:** `exported_by` and `granted_by` are free text. The adapter needs a mapping to registered people.
4. **#17:** the verifier and the security reviewer need their own keys. Each signs what `verifyPatch` or `securityReview` returns before it goes to the scheduler.
5. **#16:** nothing to change. `authenticate` is the right port.
6. **Whoever builds the host:** authenticate the actor before `openSession`. No code does that today (threat D13).
